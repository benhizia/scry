"""Modele intermediaire de BuffyPyGen.

Pourquoi une couche intermediaire plutot que de promener des objets pygccxml
dans toute l'application : les declarations pygccxml sont vivantes, couteuses,
non serialisables et pleines de cas particuliers. Une fois converties ici, on
obtient des donnees plates, testables sans castxml, serialisables en JSON, et
consommables aussi bien par l'UI ImGui que par les templates Jinja ou, plus
tard, par un lecteur de memoire partagee.

L'invariant central pour le futur visualiseur memoire : chaque Field porte un
offset ABSOLU depuis le debut de la structure racine. Un lecteur SHM n'a alors
besoin que d'un pointeur de base et de cet offset.
"""

import fnmatch
import re
from dataclasses import dataclass, field as dc_field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Natures de champ.
FUNDAMENTAL = "fundamental"
ENUM = "enum"
STRUCT = "struct"
UNION = "union"
CLASS = "class"
POINTER = "pointer"
ARRAY = "array"
FUNCTION = "function"
UNKNOWN = "unknown"
# Sous-objet d'une classe de base : ses membres sont ses enfants.
BASE = "base"

AGGREGATES = (STRUCT, UNION, CLASS, BASE)


@dataclass
class Field:
    """Une donnee membre, eventuellement composite."""

    name: str
    type_name: str
    kind: str
    offset: int = 0                  # relatif au parent immediat, en octets
    abs_offset: int = 0              # depuis la racine, en octets
    size: Optional[int] = None       # en octets, None si inconnu
    access_path: str = ""            # "obj.origin.lat"
    # Nom complet du type classe ou enum ("testgen::FlightPlan::Leg"). Vide
    # pour un type anonyme ou fondamental. Sert de cle aux bindings pybind11.
    qualified_type: str = ""
    # Type fondamental reel quand type_name est un alias du tiers : 'typedef float Vitesse'
    # donne type_name '::Vitesse' et base_type 'float'. Vide sinon. type_name reste ce que
    # l'on montre ; pour savoir comment LIRE les octets, passer par scalar_type.
    base_type: str = ""

    # Tableaux
    array_len: Optional[int] = None
    elem_type: Optional[str] = None
    # Nature de l'element le plus interieur d'un tableau, toutes dimensions
    # traversees : ENUM pour 'Mode m[3][4]', POINTER pour 'T* p[2]', STRUCT pour
    # 'S s[2][3]'. Vide hors tableau. Pour un tableau d'enums, enum_items et
    # enum_type sont ceux de l'enum element. On ne la devine plus sur elem_type.
    elem_kind: str = ""

    # Conteneur STL reconnu : "vector" pour l'instant, vide sinon. Ses elements
    # ne sont PAS dans la structure : ils vivent au bout d'un pointeur, et leur
    # nombre change a l'execution. C'est pourquoi ils ne sont pas des children,
    # qui seraient comptes dans le padding et parcourus comme des membres.
    # 'elem' decrit l'element, membres compris, avec des offsets comptes depuis
    # SON debut et non depuis la structure englobante. A ne pas confondre avec
    # elem_type, qui n'est que l'ecriture de l'element d'un tableau.
    container: str = ""
    elem: Optional["Field"] = None

    # Champs de bits
    bit_width: Optional[int] = None
    bit_offset: Optional[int] = None  # bits depuis abs_offset

    # Enums
    enum_values: List[str] = dc_field(default_factory=list)
    # Paires (nom, valeur) telles que declarees : rien ne garantit 0, 1, 2...
    enum_items: List[Tuple[str, int]] = dc_field(default_factory=list)
    enum_type: str = ""              # nom qualifie de l'enum
    enum_base: str = ""              # type sous-jacent ("unsigned char"), "" si inconnu

    # Drapeaux
    is_static: bool = False
    is_anonymous: bool = False
    is_const: bool = False
    # "public", "protected" ou "private". offsetof n'est permis, hors de la
    # classe, que sur un membre public.
    access: str = "public"

    # Agregat polymorphe : son offset 0 est un pointeur de vtable.
    is_polymorphic: bool = False

    # Raison d'un arret de descente : "depth", "cycle", "opaque", "pointer",
    # "virtual" pour une base virtuelle, dont l'offset n'est pas constant
    truncated: str = ""

    # Commentaire de documentation relu dans le header, '' si aucun.
    doc: str = ""

    children: List["Field"] = dc_field(default_factory=list)

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def scalar_type(self) -> str:
        """Le type a lire dans la memoire : le type reel d'un alias, sinon type_name."""
        return self.base_type or self.type_name

    @property
    def enum_unsigned(self) -> bool:
        """Enum a type sous-jacent non signe : X = 200 sur un uint8_t se lit 200.

        Le compilateur donne ce type (enum_base). Il compte meme quand toutes les
        valeurs declarees sont petites : sur 3 bits, 5 se lit 5 ou -3 selon lui.
        Sans lui (modele construit a la main), une valeur declaree qui ne tient qu'en
        non signe sur la taille de l'enum ne laisse aucun doute ; sinon, signe.
        """
        if ENUM not in (self.kind, self.elem_kind):
            return False
        if self.enum_base:
            return not is_signed_type(self.enum_base, element_size(self))
        if not self.enum_items:
            return False
        bits = 8 * (element_size(self) or 4)
        return any(value >= 1 << (bits - 1) for _, value in self.enum_items)

    @property
    def is_bitfield(self) -> bool:
        return self.bit_width is not None

    @property
    def bits_signed(self) -> bool:
        """Un champ de bits se lit-il avec un signe ? -3 sur 5 bits se lit -3, pas 29."""
        if self.kind == ENUM:
            return not self.enum_unsigned
        return is_signed_type(self.scalar_type, self.size)

    @property
    def is_flexible(self) -> bool:
        """Tableau de taille nulle ou flexible ('uint8_t charge[]'), en fin de message de
        taille variable : sizeof ne le compte pas, la charge suit la structure."""
        return self.kind == ARRAY and self.array_len == 0

    @property
    def atomic_value(self) -> Optional["Field"]:
        """La valeur d'un std::atomic<T> de meme taille que T, decrite comme un T a la meme
        place ; None sinon. Ses membres sont prives : sans cela, ce n'etait qu'un bloc."""
        return self.elem if self.container == "atomic" else None

    @property
    def is_readable(self) -> bool:
        """Lisible directement depuis un buffer memoire par offset."""
        return (
            self.kind in (FUNDAMENTAL, ENUM, POINTER)
            and not self.is_static
            and self.size is not None
        )

    def label(self) -> str:
        if self.kind == BASE:
            return "(base%s) %s" % (" virtuelle" if self.truncated == "virtual" else "",
                                    self.type_name)
        if self.is_bitfield:
            return "%s : %d" % (self.name, self.bit_width)
        if self.array_len is not None:
            return "%s[%d]" % (self.name, self.array_len)
        return self.name or "<anonyme>"

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "name": self.name,
            "label": self.label(),
            "type": self.type_name,
            "base_type": self.base_type,
            "kind": self.kind,
            "offset": self.offset,
            "abs_offset": self.abs_offset,
            "size": self.size,
            "access_path": self.access_path,
            "qualified_type": self.qualified_type,
            "array_len": self.array_len,
            "elem_type": self.elem_type,
            "elem_kind": self.elem_kind,
            "container": self.container,
            "elem": self.elem.to_dict() if self.elem is not None else None,
            "bit_width": self.bit_width,
            "bit_offset": self.bit_offset,
            "enum_values": list(self.enum_values),
            "enum_items": [[name, value] for name, value in self.enum_items],
            "enum_type": self.enum_type,
            "enum_base": self.enum_base,
            "enum_unsigned": self.enum_unsigned,
            "is_static": self.is_static,
            "is_anonymous": self.is_anonymous,
            "is_const": self.is_const,
            "access": self.access,
            "is_polymorphic": self.is_polymorphic,
            "truncated": self.truncated,
            "is_readable": self.is_readable,
            "doc": self.doc,
        }
        d["children"] = [c.to_dict() for c in self.children]
        return d


def padding_spans(fields: List[Field], size: Optional[int]) -> List[Tuple[int, int]]:
    """Intervalles [debut, fin) non couverts par un membre, relatifs au parent.

    Fusion d'intervalles et non somme des tailles : les unions se recouvrent,
    et plusieurs champs de bits partagent la meme unite de stockage. Une somme
    naive donnerait un resultat faux. Le padding de fin, qui arrondit sizeof
    a un multiple de alignof, est inclus.
    """
    if size is None:
        return []
    spans = sorted(_covered(f) for f in fields if not f.is_static and f.size is not None)
    holes = []
    cursor = 0
    for start, end in spans:
        if start > cursor:
            holes.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < size:
        holes.append((cursor, size))
    return holes


def bit_storage_unit(byte_offset: int, bit_offset: Optional[int], bit_width: Optional[int],
                     size: Optional[int]) -> Optional[Tuple[int, int, int]]:
    """(offset, taille, bit) de l'unite de stockage d'un champ de bits.

    Le modele donne l'octet du premier bit (byte_offset) et le bit dans cet octet.
    Les compilateurs (MSVC, GCC, Clang, hors 'packed') rangent un champ de bits
    dans une unite de la taille de son type, alignee sur cette taille : on
    retrouve cette unite, et la position du champ en bits depuis son poids
    faible. Un champ qui deborderait de l'unite alignee (struct 'packed') est
    decrit sur le plus petit nombre d'octets (1, 2, 4 ou 8) qui le contient.
    None : plus de 64 bits.
    """
    size = size or 4
    total = byte_offset * 8 + (bit_offset or 0)
    width = bit_width or 0
    if size in (1, 2, 4, 8):
        start = (total // (size * 8)) * size
        bit = total - start * 8
        if bit + width <= size * 8:
            return start, size, bit
    start, bit = total // 8, total % 8
    for n in (1, 2, 4, 8):
        if bit + width <= n * 8:
            return start, n, bit
    return None


def _covered(f: "Field") -> Tuple[int, int]:
    """[debut, fin) occupe par un membre, relatif au parent.

    Un champ de bits occupe son unite de stockage, pas [offset, offset + sizeof) :
    son offset est l'octet de son premier bit, qui peut etre au milieu de
    l'unite ('char a; int b : 4;' sous gcc met b dans l'int a l'offset 0, bit 8).
    Compter depuis cet octet deborderait sur le padding qui suit.
    """
    if f.is_bitfield:
        unit = bit_storage_unit(f.offset, f.bit_offset, f.bit_width, f.size)
        if unit is not None:
            return unit[0], unit[0] + unit[1]
    return f.offset, f.offset + f.size


def matches_type(name: str, patterns: Sequence[str]) -> bool:
    """Nom qualifie confronte a des motifs glob : 'testgen::*', '*::Vec3', 'Etat'.

    Un motif sans joker vaut aussi pour les types imbriques de celui qu'il
    nomme : 'testgen::FlightPlan' retient 'testgen::FlightPlan::Leg'. Sans
    cela, filtrer une structure ferait disparaitre ses propres types.
    """
    for pattern in patterns:
        pattern = pattern.strip()
        if not pattern:
            continue
        if fnmatch.fnmatchcase(name, pattern):
            return True
        if not any(c in pattern for c in "*?[") and name.startswith(pattern + "::"):
            return True
    return False


def select_types(structs: Sequence["Struct"], include: Sequence[str] = (),
                 exclude: Sequence[str] = ()) -> Tuple[List["Struct"], List[str]]:
    """(types retenus, noms des types ecartes).

    Sans include, tout est retenu. exclude l'emporte toujours sur include,
    comme [pybind] hide l'emporte sur expose. Un header tiers tire des
    centaines de types : sans filtre, les IHM, scry dump et le code genere
    deviennent illisibles.
    """
    include = [p for p in include if p and p.strip()]
    exclude = [p for p in exclude if p and p.strip()]
    if not include and not exclude:
        return list(structs), []
    gardes, ecartes = [], []
    for struct in structs:
        garde = (not include or matches_type(struct.name, include)) \
            and not matches_type(struct.name, exclude)
        (gardes if garde else ecartes).append(struct)
    return gardes, [s.name for s in ecartes]


def layout_items(fields: List[Field], size: Optional[int], with_holes: bool = True):
    """Membres et trous tries par offset relatif.

    Retourne des triplets (offset, field, None) ou (offset, None, (debut, fin)).
    A offset egal, un trou passe avant le membre, et les membres gardent
    l'ordre du source : unions et champs de bits restent lisibles. Partage par
    l'IHM Python et le generateur C++, pour que les deux affichent les memes
    lignes.
    """
    items = [(f.offset, 1, i, f, None) for i, f in enumerate(fields)]
    if with_holes:
        items += [(start, 0, i, None, (start, end))
                  for i, (start, end) in enumerate(padding_spans(fields, size))]
    items.sort(key=lambda it: it[:3])
    return [(offset, fld, span) for offset, _, _, fld, span in items]


_DIM_RE = re.compile(r"\[(\d+)\]")


def element_count(fld: Field) -> int:
    """Nombre d'elements d'un tableau, toutes dimensions : 12 pour 'int m[3][4]'
    (array_len 3, elem_type 'int [4]'). 1 hors tableau."""
    if fld.kind != ARRAY or not fld.array_len:
        return 1
    count = fld.array_len
    for dim in _DIM_RE.findall(fld.elem_type or ""):
        count *= int(dim)
    return count


def element_size(fld: Field) -> Optional[int]:
    """Taille d'un element le plus interieur ; la taille du champ hors tableau."""
    if fld.size is None:
        return None
    count = element_count(fld)
    return fld.size // count if count else None


def enum_cases(fld: Field) -> List[Tuple[int, str]]:
    """(valeur, nom) d'une enum, valeur ramenee au signe de son type sous-jacent.

    C'est ainsi que la memoire est lue, en Python comme en C++ : une valeur
    0xFF sur un octet se lit -1 pour un type signe, 255 pour un type non signe
    ('enum class E : uint8_t'). Les alias de meme valeur sont ecartes, sinon
    un switch C++ aurait deux cas identiques. Sans valeurs connues, on retombe
    sur les noms seuls, numerotes a partir de 0.
    """
    bits = 8 * (element_size(fld) or 4)
    items = fld.enum_items or [(name, i) for i, name in enumerate(fld.enum_values)]
    out, seen = [], set()
    for name, value in items:
        value &= (1 << bits) - 1
        if not fld.enum_unsigned and value >= 1 << (bits - 1):
            value -= 1 << bits
        if value in seen:
            continue
        seen.add(value)
        out.append((value, name))
    return out


def enum_name(fld: Field, value: int) -> Optional[str]:
    """Nom de l'enumerateur pour une valeur lue comme le fait read_enum, ou None."""
    return dict(enum_cases(fld)).get(value)


def _fnv1a64(text: str) -> int:
    h = 0xCBF29CE484222325
    for byte in text.encode("utf-8"):
        h = ((h ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def shows_holes(fld: Field) -> bool:
    """Un agregat imbrique n'affiche ses trous que s'il a un membre visible.

    std::string, std::map et la plupart des classes n'ont que des membres
    prives : avec include_non_public = false, ils n'ont aucun enfant, et tout
    leur contenu serait compte a tort comme du padding.
    """
    return fld.kind in AGGREGATES and any(not c.is_static for c in fld.children)


def hole_label(start: int, end: int, vptr: bool = False) -> str:
    """Libelle d'un trou. Sur un type polymorphe, le trou a l'offset 0 est le
    pointeur de vtable, et le cas echeant les membres des classes de base."""
    size = end - start
    if vptr:
        return "[vptr %d o]" % size if size == 8 else "[vptr et bases %d o]" % size
    return "[padding %d o]" % size


@dataclass
class Struct:
    """Une structure de premier niveau, racine d'un arbre de Field."""

    name: str
    kind: str = STRUCT
    size: Optional[int] = None
    align: Optional[int] = None
    header: str = ""
    is_polymorphic: bool = False
    # Constructible par defaut sans lier la bibliotheque du tiers : aucun
    # constructeur par defaut, de la classe, de ses bases ou de ses membres,
    # n'est defini hors du header. Faux, le visualiseur natif ne tente pas de
    # construire d'instance, ce qui echouerait a l'edition des liens.
    inline_constructible: bool = True
    doc: str = ""
    fields: List[Field] = dc_field(default_factory=list)

    def walk(self):
        """Parcours prefixe de tous les champs, profondeur incluse."""
        stack = [(f, 0) for f in reversed(self.fields)]
        while stack:
            node, depth = stack.pop()
            yield node, depth
            for child in reversed(node.children):
                stack.append((child, depth + 1))

    def leaves(self):
        for node, _ in self.walk():
            if node.is_leaf and node.is_readable:
                yield node

    @property
    def layout_hash(self) -> int:
        """Empreinte du layout, FNV-1a 64 bits.

        Couvre le nom, sizeof, alignof et, pour chaque membre parcouru, chemin,
        offset absolu, taille, type et bits. Deux programmes qui annoncent la
        meme empreinte lisent les memes octets de la meme facon. La meme valeur
        est emise en C++ (abi_checks.generated.h) et dans le JSON du modele.

        Le type derriere un alias compte : 'typedef float Vitesse' devenu 'typedef int Vitesse'
        ne change ni nom, ni taille, mais les octets ne se lisent plus pareil. De meme le
        signe d'une enum. Un type sans alias ni enum non signee garde son empreinte.
        """
        parts = ["%s|%s|%s" % (self.name, self.size, self.align)]
        for f, _ in self.walk():
            lu = "=" + f.base_type if f.base_type else "=unsigned" if f.enum_unsigned else ""
            parts.append("%s|%s|%s|%s|%s|%s" % (f.access_path, f.abs_offset, f.size,
                                                f.type_name + lu, f.bit_offset, f.bit_width))
        return _fnv1a64("\n".join(parts))

    def padding_spans(self) -> List[Tuple[int, int]]:
        """Trous du premier niveau, voir padding_spans()."""
        return padding_spans(self.fields, self.size)

    def padding_bytes(self) -> Optional[int]:
        """Octets non couverts par un membre, au premier niveau.

        Sur un type polymorphe, le pointeur de vtable en fait partie : il
        n'est pas un membre declare.
        """
        if self.size is None:
            return None
        return sum(end - start for start, end in self.padding_spans())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "size": self.size,
            "align": self.align,
            "header": self.header,
            "is_polymorphic": self.is_polymorphic,
            "inline_constructible": self.inline_constructible,
            "doc": self.doc,
            "padding": self.padding_bytes(),
            "layout_hash": "0x%016X" % self.layout_hash,
            "fields": [f.to_dict() for f in self.fields],
        }


@dataclass
class Variable:
    """Variable globale declaree dans un header : 'extern Etat g_etat;'.

    Son type est decrit par un Field, comme un membre : meme nature, meme
    taille, memes enfants. C'est ce que les bindings exposent par reference a
    un script Python embarque. Les variables 'static' d'un header sont
    ecartees au parsing : chaque unite de compilation en a sa propre copie, et
    lier celle des bindings serait lier la mauvaise.
    """

    name: str                        # "g_etat"
    qualified_name: str              # "app::g_etat"
    field: Field
    is_const: bool = False
    header: str = ""

    @property
    def namespace(self) -> str:
        """"app::detail::g" -> "app::detail", "" a la racine."""
        head, sep, _ = self.qualified_name.rpartition("::")
        return head if sep else ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "qualified_name": self.qualified_name,
            "is_const": self.is_const,
            "header": self.header,
            "type": self.field.to_dict(),
        }


@dataclass
class TypeRef:
    """Type tel qu'il apparait dans une signature : retour ou argument.

    Deux ecritures cohabitent, parce qu'elles ne servent pas a la meme chose.
    'cpp' est l'ecriture exacte du compilateur, 'const app::Etat &' : c'est la
    seule qui puisse lever une surcharge dans un static_cast. 'base' decrit le
    type une fois otes const, reference et pointeur : c'est lui qui doit etre
    enregistre en Python pour que la liaison compile, et lui qui donne
    l'indication de type du stub. Un argument n'a ni offset ni membres : base
    ne descend pas dans la structure.
    """

    cpp: str                         # "const app::Etat &", tel quel
    base: Optional[Field] = None     # type nu, None pour void
    is_reference: bool = False
    is_pointer: bool = False
    is_const: bool = False           # const porte par le type nu
    is_array: bool = False           # 'int a[4]' en argument : decroit en pointeur

    @property
    def is_void(self) -> bool:
        return self.base is None

    @property
    def is_cstring(self) -> bool:
        """'const char*' : une chaine C, pas une adresse a exposer en entier."""
        return (self.is_pointer and self.base is not None
                and self.base.kind == FUNDAMENTAL
                and canonical_type(self.base.scalar_type, 1) in ("char", "signed char",
                                                               "unsigned char"))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cpp": self.cpp,
            "is_reference": self.is_reference,
            "is_pointer": self.is_pointer,
            "is_const": self.is_const,
            "is_void": self.is_void,
            "base": self.base.to_dict() if self.base is not None else None,
        }


@dataclass
class Argument:
    """Un argument de fonction. 'default' est l'expression C++ du defaut, telle
    que le compilateur l'a vue ('2', '1.5', '"x"'), vide s'il n'y en a pas."""

    name: str
    type: TypeRef
    default: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "default": self.default, "type": self.type.to_dict()}


@dataclass
class Function:
    """Une fonction libre d'un header, ou une methode publique d'une classe.

    C'est ce qui fait passer un script embarque de « lire et ecrire » a
    « piloter » : appeler reset() ou set_mode(Mode::Vol) au lieu de reposer des
    variables une par une.

    'is_inline' dit que la definition est dans le header. Une fonction
    seulement DECLAREE vit dans la bibliotheque du tiers : lier le module
    dessus echouerait a l'edition des liens. C'est la raison pour laquelle le
    generateur ne l'expose que si la configuration la nomme explicitement.
    """

    name: str                        # "set_mode"
    qualified_name: str              # "app::set_mode"
    returns: TypeRef
    args: List[Argument] = dc_field(default_factory=list)
    owner: str = ""                  # classe proprietaire, "" si fonction libre
    is_inline: bool = False
    is_static: bool = False          # methode statique : pas de self
    is_const: bool = False           # methode const
    is_virtual: bool = False
    is_variadic: bool = False
    access: str = "public"           # methode : "public", "protected", "private"
    doc: str = ""
    header: str = ""

    @property
    def is_method(self) -> bool:
        return bool(self.owner)

    @property
    def namespace(self) -> str:
        """Namespace d'une fonction libre, "" a la racine. Pour une methode,
        c'est le namespace de sa classe."""
        head, sep, _ = (self.owner or self.qualified_name).rpartition("::")
        return head if sep else ""

    @property
    def signature(self) -> str:
        """'double app::marge(const app::Etat &) const', pour les rapports et
        pour distinguer deux surcharges."""
        args = ", ".join(a.type.cpp for a in self.args)
        if self.is_variadic:
            args = (args + ", ..." if args else "...")
        return "%s %s(%s)%s" % (self.returns.cpp, self.qualified_name, args,
                                " const" if self.is_const else "")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "qualified_name": self.qualified_name,
            "signature": self.signature,
            "owner": self.owner,
            "is_inline": self.is_inline,
            "is_static": self.is_static,
            "is_const": self.is_const,
            "is_virtual": self.is_virtual,
            "is_variadic": self.is_variadic,
            "access": self.access,
            "doc": self.doc,
            "header": self.header,
            "returns": self.returns.to_dict(),
            "args": [a.to_dict() for a in self.args],
        }


def select_functions(functions: Sequence["Function"], type_names: Sequence[str] = None,
                     include: Sequence[str] = (), exclude: Sequence[str] = ()
                     ) -> Tuple[List["Function"], List[str]]:
    """(fonctions retenues, signatures ecartees), memes motifs que select_types.

    Deux raisons d'ecarter une fonction. Son nom qualifie ne passe pas le
    filtre, comme pour un type. Ou bien c'est la methode d'une classe que le
    filtre a deja retiree : la garder promettrait d'appeler une classe absente
    du module. type_names a None ne verifie pas les proprietaires, ce qui sert
    aux tests du filtre seul.
    """
    kept_types = None if type_names is None else set(type_names)
    gardes, ecartes = [], []
    for fn in functions:
        garde = (not include or matches_type(fn.qualified_name, include)) \
            and not matches_type(fn.qualified_name, exclude)
        if garde and kept_types is not None and fn.owner and fn.owner not in kept_types:
            garde = False
        (gardes if garde else ecartes).append(fn)
    return gardes, [fn.signature for fn in ecartes]


# ---------------------------------------------------------------------------
# Correspondance type C++ -> format ImGui, utilisee par le generateur
# ---------------------------------------------------------------------------
PRINTF_FORMATS = {
    "bool": ("%s", '{expr} ? "true" : "false"'),
    "char": ("'%c'", "{expr}"),
    "signed char": ("%hhd", "{expr}"),
    "unsigned char": ("%hhu", "{expr}"),
    "short int": ("%hd", "{expr}"),
    "short unsigned int": ("%hu", "{expr}"),
    "int": ("%d", "{expr}"),
    "unsigned int": ("%u", "{expr}"),
    "long int": ("%ld", "{expr}"),
    "long unsigned int": ("%lu", "{expr}"),
    # Conversion explicite : sous Linux (LP64), uint64_t et size_t sont des
    # unsigned long, pas des unsigned long long, et %llu n'y correspond pas.
    "long long int": ("%lld", "static_cast<long long>({expr})"),
    "long long unsigned int": ("%llu", "static_cast<unsigned long long>({expr})"),
    # %.6g comme scry.runtime.memory.decode : l'IHM Python et le visualiseur
    # C++ affichent ainsi les memes chaines pour les memes octets.
    "float": ("%.6g", "static_cast<double>({expr})"),
    "double": ("%.6g", "{expr}"),
    "long double": ("%.6Lg", "{expr}"),
    # Caracteres larges : leur code, en decimal (memes chaines que scry.runtime.memory).
    "wchar_t": ("%lld", "static_cast<long long>({expr})"),
    "char8_t": ("%lld", "static_cast<long long>({expr})"),
    "char16_t": ("%lld", "static_cast<long long>({expr})"),
    "char32_t": ("%lld", "static_cast<long long>({expr})"),
}
# Ce ne sont pas des nombres pour numpy ni pour pybind (wchar_t devient une str d'un caractere).
WIDE_CHARS = ("wchar_t", "char8_t", "char16_t", "char32_t")


# Alias de taille fixe : pygccxml rend le nom du typedef ('::uint64_t'), pas le
# type fondamental. Sans cette table, aucun entier de <cstdint> n'est decode.
FIXED_WIDTH_ALIASES = {
    "int8_t": "signed char",
    "uint8_t": "unsigned char",
    "int16_t": "short int",
    "uint16_t": "short unsigned int",
    "int32_t": "int",
    "uint32_t": "unsigned int",
    "int64_t": "long long int",
    "uint64_t": "long long unsigned int",
}
# Alias dont la taille depend de l'architecture : resolus par la taille du champ.
SIZED_ALIASES = {
    "size_t": ("unsigned int", "long long unsigned int"),
    "uintptr_t": ("unsigned int", "long long unsigned int"),
    "ptrdiff_t": ("int", "long long int"),
    "intptr_t": ("int", "long long int"),
}


_CV_RE = re.compile(r"\b(?:const|volatile)\b")


def canonical_type(type_name: str, size: Optional[int] = None) -> str:
    """Type fondamental derriere un alias standard, sinon le nom tel quel.

    const et volatile sont retires : pygccxml ecrit 'float volatile' ou
    '::uint16_t const', et les octets se lisent comme ceux du type nu. Sans
    cela, un 'volatile float' (courant dans une structure partagee) n'etait
    decode nulle part, et le .rvndesc le decrivait comme un entier.
    """
    name = " ".join(_CV_RE.sub(" ", type_name).split())
    bare = name
    for prefix in ("::", "std::", "::std::"):
        if bare.startswith(prefix):
            bare = bare[len(prefix):]
    if bare in FIXED_WIDTH_ALIASES:
        return FIXED_WIDTH_ALIASES[bare]
    if bare in SIZED_ALIASES:
        small, large = SIZED_ALIASES[bare]
        return large if size == 8 else small
    return name


def is_signed_type(type_name: str, size: Optional[int] = None) -> bool:
    """Type entier signe ? 'char' l'est (x86) ; wchar_t, 4 octets sous Linux seulement."""
    canon = canonical_type(type_name, size)
    if canon == "wchar_t":
        return size == 4
    return canon not in ("bool", "char8_t", "char16_t", "char32_t") and "unsigned" not in canon


def printf_for(type_name: str, size: Optional[int] = None):
    """Retourne (format, expression) pour un type fondamental, sinon None.
    Les alias de <cstdint> et <cstddef> sont ramenes a leur type fondamental."""
    return PRINTF_FORMATS.get(canonical_type(type_name, size))
