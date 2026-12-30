"""Arbre d'affichage, construit depuis le modele et non depuis pygccxml.

Un noeud ne contient que des donnees deja resolues : un membre du modele, la
structure racine, ou un trou de padding. Les trous sont de vrais noeuds, places
a leur offset parmi les membres : c'est ce qui permet de voir OU se trouve le
padding, et pas seulement combien il y en a.

Tout ici est pur Python et se teste sans imgui.
"""

from dataclasses import replace
from typing import List, Optional, Set, Tuple

from scry import model
from scry.codegen.raven import unit_of
from scry.runtime.memory import element

PADDING = "padding"
# Un tableau ouvert montre au plus autant d'elements : au-dela, une ligne le dit.
MAX_ELEMENTS = 4096


class TreeNode(object):
    """Un noeud. Ses enfants ne sont crees qu'a la premiere demande : un tableau de
    1 000 structures n'en coute aucun tant qu'on ne l'ouvre pas."""

    def __init__(self, name, field=None, struct=None, span=None, label=None, model_field=None,
                 moved=None):
        self.name = name
        self.field = field            # model.Field ou None, a sa vraie place
        self.struct = struct          # model.Struct pour la racine
        self.span = span              # (debut, fin) absolus pour un trou
        self.label = label or name    # texte affiche
        self.parent = None
        self.id = name
        # Le Field du modele dont vient ce noeud : le meme pour tous les elements d'un
        # tableau. C'est lui que retient le filtre.
        self.model_field = model_field if model_field is not None else field
        # Dans l'element i d'un tableau : (octets, chemin du modele, chemin reel) pour
        # deplacer les membres, que le modele ne decrit que pour l'element 0.
        self.moved = moved
        self._children = None         # type: Optional[List[TreeNode]]
        self._ids = set()
        self.segments = None          # voir top_level_segments

    @property
    def children(self) -> "List[TreeNode]":
        if self._children is None:
            self._children = []
            _add_children(self)
        return self._children

    @property
    def has_children(self) -> bool:
        """Sans les creer."""
        if self.is_root:
            return bool(self.struct.fields or self.struct.size)
        return not self.is_padding and (bool(self.field.children) or _is_open_array(self.field))

    def add(self, child: "TreeNode") -> "TreeNode":
        child.parent = self
        child.id = "%s/%s" % (self.id, child.name)
        # Deux freres de meme libelle (deux unions anonymes) auraient le meme id :
        # la selection et le filtre de l'IHM tomberaient sur le premier. Le
        # suivant prend un suffixe.
        n = 2
        base = child.id
        while child.id in self._ids:
            child.id = "%s#%d" % (base, n)
            n += 1
        self._ids.add(child.id)
        self.children.append(child)
        return child

    # -- nature -------------------------------------------------------------
    @property
    def is_root(self) -> bool:
        return self.struct is not None

    @property
    def is_padding(self) -> bool:
        return self.span is not None

    @property
    def kind(self) -> str:
        if self.is_padding:
            return PADDING
        if self.is_root:
            return self.struct.kind
        return self.field.kind

    # -- colonnes -----------------------------------------------------------
    @property
    def type_name(self) -> str:
        if self.is_padding:
            return ""
        if self.is_root:
            return self.struct.name
        return self.field.type_name

    @property
    def offset(self) -> Optional[int]:
        """Offset absolu depuis la racine."""
        if self.is_padding:
            return self.span[0]
        if self.is_root:
            return 0
        if self.field.is_static:
            return None
        return self.field.abs_offset

    @property
    def size(self) -> Optional[int]:
        if self.is_padding:
            return self.span[1] - self.span[0]
        if self.is_root:
            return self.struct.size
        return self.field.size

    @property
    def note(self) -> str:
        if self.field is None:
            return ""
        if _is_open_array(self.field) and self.field.array_len > MAX_ELEMENTS:
            return "%d premiers éléments" % MAX_ELEMENTS
        return TRUNCATION_NOTES.get(self.field.truncated, "")

    @property
    def unit(self) -> str:
        """'m/s' quand le commentaire du membre commence par [m/s]. Les elements d'un tableau
        ont celle du tableau."""
        return unit_of(self.model_field) if self.model_field is not None else ""

    def walk(self, depth=0):
        yield self, depth
        for child in self.children:
            for item in child.walk(depth + 1):
                yield item


TRUNCATION_NOTES = {
    "cycle": "cycle interrompu",
    "depth": "profondeur max",
    "pointer": "pointeur non suivi",
    "opaque": "type incomplet",
    "virtual": "base virtuelle",
    "offset": "offset inconnu",
}


def _is_open_array(fld: model.Field) -> bool:
    """Tableau dont on montre les elements. Pas un char[50] : il se lit comme un texte."""
    return fld.kind == model.ARRAY and bool(fld.array_len and fld.size) \
        and fld.elem_type != "char"


def _add_children(node: TreeNode):
    if node.is_root:
        s = node.struct
        _add_members(node, s.fields, 0, s.size, with_holes=True, polymorphic=s.is_polymorphic)
    elif node.is_padding:
        return
    elif _is_open_array(node.field):
        _add_elements(node)
    else:
        f = node.field
        _add_members(node, f.children, f.abs_offset, f.size, with_holes=model.shows_holes(f),
                     polymorphic=f.is_polymorphic)


def _add_elements(node: TreeNode):
    """Un noeud par element, chacun a son offset."""
    fld = node.field
    for i in range(min(fld.array_len, MAX_ELEMENTS)):
        item = element(fld, i)
        proto = node.model_field.children[0] if node.model_field.children else None
        moved = None
        if proto is not None:
            moved = (item.abs_offset - proto.abs_offset, proto.access_path, item.access_path)
        node.add(TreeNode(item.name, field=item, model_field=proto or node.model_field,
                          moved=moved))


def _add_members(parent: TreeNode, fields: List[model.Field], base_abs: int,
                 size: Optional[int], with_holes: bool, polymorphic: bool = False):
    for _, fld, hole in model.layout_items(fields, size, with_holes):
        if hole is not None:
            start, end = hole
            span = (base_abs + start, base_abs + end)
            parent.add(TreeNode("#pad@%d" % span[0], span=span,
                                label=model.hole_label(start, end, polymorphic and start == 0)))
            continue
        parent.add(TreeNode(fld.label(), field=_move(fld, parent.moved), model_field=fld,
                            moved=parent.moved))


def _move(fld: model.Field, moved) -> model.Field:
    """Le membre d'un element de tableau, ramene a l'offset et au chemin de cet element."""
    if moved is None:
        return fld
    shift, old, new = moved
    return replace(fld, abs_offset=fld.abs_offset + shift,
                   access_path=fld.access_path.replace(old, new, 1),
                   elem=_move(fld.elem, moved) if fld.container == "atomic" else fld.elem)


def build_tree(struct_info: model.Struct) -> TreeNode:
    """Convertit une Struct du modele en arbre affichable, trous compris."""
    return TreeNode(struct_info.name, struct=struct_info)


def filter_structs(structs, motif: str):
    """(index, structure) des structures a afficher pour un motif.

    Un motif contenant un joker est traite comme un glob sur le nom qualifie ;
    sinon c'est une recherche de texte sans egard a la casse, parce que taper
    'app' doit suffire. Ce filtre ne retire rien du modele : voir
    [introspection] include_types pour cela.
    """
    motif = (motif or "").strip()
    if not motif:
        return list(enumerate(structs))
    if any(c in motif for c in "*?["):
        return [(i, s) for i, s in enumerate(structs)
                if model.matches_type(s.name, [motif])]
    bas = motif.lower()
    return [(i, s) for i, s in enumerate(structs) if bas in s.name.lower()]


def find(root: TreeNode, node_id: Optional[str]) -> Optional[TreeNode]:
    """Noeud d'un id, en ne descendant que dans les branches qui y menent."""
    if node_id is None:
        return None
    node = root
    while node is not None and node.id != node_id:
        node = next((c for c in node.children if node_id.startswith(c.id)
                     and node_id[len(c.id):len(c.id) + 1] in ("", "/")), None)
    return node


def filter_fields(root: TreeNode, text: str) -> Optional[Set[int]]:
    """Membres du modele a montrer pour un filtre : ceux qui correspondent et leurs
    ancetres, par id(). None si le filtre est vide, c'est-a-dire tout afficher.

    Cherche dans le modele et non dans l'arbre : les elements d'un tableau partagent
    le meme membre, il est inutile de les creer tous pour les comparer.
    """
    needle = text.strip().lower()
    if not needle:
        return None
    keep = set()

    def visit(fld: model.Field) -> bool:
        matched = needle in fld.label().lower() or needle in fld.type_name.lower()
        for child in fld.children:
            matched = visit(child) or matched
        if matched:
            keep.add(id(fld))
        return matched

    for fld in root.struct.fields:
        visit(fld)
    return keep


def is_kept(node: TreeNode, keep: Optional[Set[int]]) -> bool:
    return keep is None or node.is_root or id(node.model_field) in keep


# Un filtre ouvre tout seul les tableaux jusqu'a cette longueur.
MAX_AUTO_OPEN = 32


def _is_open(node: TreeNode, depth: int, toggled, filtering: bool) -> bool:
    is_array = node.kind == model.ARRAY
    if filtering and (not is_array or node.field.array_len <= MAX_AUTO_OPEN):
        return True             # un filtre deplie les branches qui correspondent
    return (depth < 2 and not is_array) != (node.id in toggled)


def visible_rows(root: TreeNode, toggled=frozenset(), keep: Optional[Set[int]] = None
                 ) -> List[Tuple[TreeNode, int, bool]]:
    """L'arbre a plat : (noeud, profondeur, ouvert) pour chaque ligne du tableau.

    Le rendu sait ainsi combien il y a de lignes, et ne dessine que celles a l'ecran.
    toggled : ids des noeuds que l'utilisateur a ouverts ou fermes, contre le defaut.
    """
    rows = []

    def visit(node, depth):
        if not is_kept(node, keep):
            return
        opened = node.has_children and _is_open(node, depth, toggled, keep is not None)
        rows.append((node, depth, opened))
        if opened:
            for child in node.children:
                visit(child, depth + 1)

    visit(root, 0)
    return rows


def top_level_segments(root: TreeNode) -> List[Tuple[int, int, TreeNode]]:
    """Segments (debut, fin, noeud) du premier niveau, pour la carte memoire. Gardes sur la
    racine : la carte les redemande a chaque image."""
    if root.segments is None:
        root.segments = [(c.offset, c.offset + c.size, c) for c in root.children
                         if c.offset is not None and c.size]
    return root.segments
