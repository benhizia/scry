"""Glue RAVEN : descripteur .rvndesc et publication cote systeme observe.

Deux fichiers, a partir des variables globales choisies comme canaux :

- <nom>.rvndesc : le descripteur, un fichier texte ligne a ligne que raven.exe
  charge au demarrage. Il ne contient que des donnees : noms, chemins, natures,
  offsets, tailles, enums, unites. RAVEN n'est jamais recompile quand un header
  change.
- raven_publish.gen.h : compile dans le systeme observe. static_assert sur le
  layout, puis une fonction publish() qui copie chaque variable dans la trame
  de l'anneau de memoire partagee.

Format du descripteur (version 1), un enregistrement par ligne, champs separes
par des espaces, le dernier champ texte pouvant en contenir :

    rvndesc 1
    schema 0x<fnv1a64 du reste>
    endian big                       (facultatif : nombres gros-boutistes ; sans elle, little)
    frame_size <octets>
    enum <id> <nombre> <nom>
    item <valeur> <nom>
    channel <id> <offset_trame> <taille> <nb_champs> <nom>
    field <idx> <parent> <nature> <offset> <taille_elem> <nombre> <enum> <unite> <chemin>
    bits <decalage> <largeur>        (apres un champ de bits : sa place dans son unite)
    end

Les champs d'un canal suivent sa ligne 'channel', en ordre prefixe : un parent
precede toujours ses enfants. L'offset est relatif au debut du canal.

Chemins : jamais vides, sans espace, uniques dans le canal. Un membre s'ecrit
comme en C++ ('pos.x'), a travers les unions et structs anonymes et les classes
de base. Ces noeuds sans nom ont un segment synthetique : '<union@8>',
'<struct@8>' (8 : offset dans le canal) et '<base:ns::Base>'. Un membre de base
masque par un membre de meme nom garde le chemin qui passe par sa base
('<base:Base1>.a').

Une enum dont le type sous-jacent est non signe a la nature 'uint' et porte son
enum : X = 200 sur un uint8_t se lit 200, et non -56.
"""

import os
import re
from typing import List, Optional, Tuple

from scry import model

FORMAT_VERSION = 1
FRAME_ALIGN = 8

_UNIT_RE = re.compile(r"^\s*\[([^\]]+)\]")
_DIM_RE = re.compile(r"\[(\d+)\]")


def _kind(fld: model.Field, type_name: str, char_unsigned: bool = False) -> str:
    """Nature RAVEN d'une feuille : bool, int, uint, float, enum, pointer, other.

    Un champ de bits prend la nature de son type declare (uint32_t mode : 3 est un
    uint) ; sa ligne 'bits' dit ou il se trouve dans son unite de stockage.
    'char' seul a le signe de la cible (char_unsigned : voir Config.char_unsigned).
    const et volatile ne changent rien : 'float volatile' est un float (avant, il
    devenait un int, et le lecteur affichait le motif binaire du flottant).
    wchar_t suit sa taille : 2 octets non signes sous Windows, 4 signes ailleurs.
    """
    if fld.atomic_value is not None:        # std::atomic<T> : la nature de T
        return _kind(fld.atomic_value, fld.atomic_value.scalar_type, char_unsigned)
    if fld.kind == model.ENUM:
        # Type sous-jacent non signe : nature uint, avec son enum. Un lecteur qui
        # ne connait pas cette forme affiche au pire le nombre, juste.
        return "uint" if fld.enum_unsigned else "enum"
    if fld.kind == model.POINTER:
        return "pointer"
    if fld.kind in model.AGGREGATES or fld.kind == model.UNKNOWN:
        # Objet sans membre visible (classe aux membres prives, base sans donnee
        # publique, std::string) ou type non reconnu : un bloc d'octets. Avant, un
        # « int » de 32 ou 40 octets, que le lecteur ne peut pas decoder.
        return "other"
    size = model.element_size(fld)
    t = model.canonical_type(type_name, size).replace("::", " ").replace("std ", "").strip()
    if t == "bool":
        return "bool"
    if t in ("float", "double", "long double"):
        return "float"
    if t == "char":
        return "uint" if char_unsigned else "int"
    if t == "wchar_t":
        return "uint" if size == 2 else "int"
    if "unsigned" in t or t.startswith("uint") \
            or t in ("size_t", "char8_t", "char16_t", "char32_t"):
        return "uint"
    return "int"


def _array_kind(fld: model.Field, char_unsigned: bool = False) -> str:
    """Nature RAVEN des elements d'un tableau, d'apres elem_kind."""
    if fld.elem_kind == model.ENUM:
        return "uint" if fld.enum_unsigned else "enum"
    if fld.elem_kind == model.POINTER:
        return "pointer"
    if fld.elem_kind in model.AGGREGATES or fld.elem_kind == model.ARRAY:
        return "other"
    return _kind(fld, _DIM_RE.sub("", fld.elem_type or "").strip(), char_unsigned)


def _bit_unit(off: int, fld: model.Field) -> Optional[Tuple[int, int, int]]:
    """(offset, taille, bit) de l'unite de stockage d'un champ de bits, l'offset
    etant relatif au canal : voir model.bit_storage_unit."""
    return model.bit_storage_unit(off, fld.bit_offset, fld.bit_width, fld.size)


def unit_of(fld: model.Field) -> str:
    """'m/s' pour un commentaire '[m/s] vitesse sol', "" sans unite."""
    m = _UNIT_RE.match(fld.doc or "")
    return m.group(1) if m else ""


def _unit(fld: model.Field) -> str:
    return unit_of(fld).replace(" ", "_") or "-"


class _Builder(object):
    def __init__(self, char_unsigned: bool = False):
        self.char_unsigned = char_unsigned
        self.enums = {}          # type: Dict[str, Tuple[int, List[Tuple[int, str]]]]
        self.lines = []          # type: List[str]

    def enum_id(self, fld: model.Field) -> int:
        key = fld.enum_type or fld.qualified_type or fld.type_name
        if key not in self.enums:
            self.enums[key] = (len(self.enums), model.enum_cases(fld))
        return self.enums[key][0]

    def fields(self, root: model.Field) -> List[str]:
        """Lignes 'field' (et 'bits') d'un canal, chemins compris.

        Chaque champ a deux chemins possibles :
        - le chemin C++ ('pos.x'), qui traverse sans les nommer les unions et
          structs anonymes et les classes de base, comme le fait le langage ;
        - le chemin complet, ou chaque noeud traverse a un segment
          ('<base:Base1>.a').
        Le chemin C++ est retenu tant qu'il est unique dans le canal. Un membre
        de base masque par un membre de la classe derivee (ou deux bases qui
        ont un membre de meme nom) garde son chemin complet ; celui qui gagne
        la recherche de nom C++ (le moins profond en bases) garde le chemin C++.
        """
        rows = []   # type: List[list]  # [ligne sans chemin, cxx, complet, profondeur, bits]
        next_idx = [0]  # indice du prochain champ : une ligne 'bits' n'en est pas un

        def add(fmt, args, cxx, full, depth, bits=None):
            rows.append([fmt % args, cxx, full, depth, bits])

        def emit(fld, parent, cxx, full, base, depth, inner_cxx):
            """Ecrit le champ et ses enfants. inner_cxx : le chemin C++ que ses
            enfants prolongent, celui du parent pour un noeud transparent."""
            idx = next_idx[0]
            next_idx[0] += 1
            off = fld.abs_offset - base
            if not fld.children:
                self._leaf(fld, idx, parent, off, cxx, full, depth, add)
                return
            add("field %d %d struct %d %d 1 -1 -", (idx, parent, off, fld.size or 0),
                cxx, full, depth)
            # Tableau de structures : chaque element devient un champ a part
            # entiere, a son propre offset. Le modele ne decrit que l'element 0 ;
            # on le remet une fois par element en decalant la base, ce qui decale
            # du meme coup tous ses membres.
            #
            # Sans cela, seul le premier element serait enregistrable, observable
            # et tracable : le descripteur n'aurait decrit que legs[0], et
            # legs[1..3] n'auraient existe nulle part.
            if (fld.kind == model.ARRAY and fld.array_len and fld.size
                    and len(fld.children) == 1):
                elem = fld.children[0]
                esize = fld.size // fld.array_len
                for i in range(fld.array_len):
                    e_cxx, e_full = "%s[%d]" % (cxx, i), "%s[%d]" % (full, i)
                    emit(elem, idx, e_cxx, e_full, base - i * esize, depth, e_cxx)
                return
            for c in fld.children:
                if not c.is_static and c.kind != model.FUNCTION:
                    child(c, idx, inner_cxx, full, base, depth)

        def child(c, parent, prefix_cxx, prefix_full, base, depth):
            seg = _segment(c, c.abs_offset - base)
            full = _join(prefix_full, seg)
            if _transparent(c):
                # Le noeud n'a pas de nom C++ : son chemin est le chemin complet,
                # et ses membres s'ecrivent comme ceux de son parent.
                emit(c, parent, full, full, base,
                     depth + (1 if c.kind == model.BASE else 0), prefix_cxx)
            else:
                cxx = _join(prefix_cxx, seg)
                emit(c, parent, cxx, full, base, depth, cxx)

        for c in root.children:
            if not c.is_static and c.kind != model.FUNCTION:
                child(c, -1, "", "", root.abs_offset, 0)
        return _resolve_paths(rows)

    def single(self, var: model.Variable) -> List[str]:
        """Canal fait d'une seule variable sans membres (scalaire, enum,
        tableau) : une ligne, dont le chemin est le nom de la variable."""
        rows = []

        def add(fmt, args, cxx, full, depth, bits=None):
            rows.append([fmt % args, cxx, full, depth, bits])

        self._leaf(var.field, 0, -1, 0, var.name, var.name, 0, add)
        return _resolve_paths(rows)

    def _leaf(self, fld, idx, parent, off, cxx, full, depth, add):
        if fld.kind == model.ARRAY and fld.array_len:
            # Tableau multidimensionnel : 'int m[3][4]' a pour element 'int [4]'.
            # On l'aplatit en 12 int, sans quoi le lecteur verrait 3 « int » de
            # 16 octets. La nature vient de l'element le plus interieur
            # (elem_kind) : un tableau d'enums reste un tableau d'enums.
            count = model.element_count(fld)
            esize = (fld.size or 0) // count if count else 0
            kind = _array_kind(fld, self.char_unsigned)
            if kind == "other":
                # Tableau de structures sans membres decrits (plusieurs
                # dimensions) : un bloc d'octets, plutot que des « int » faux.
                count, esize = 1, fld.size or 0
        elif fld.kind == model.ARRAY:
            # Tableau de taille nulle ou flexible ('uint8_t charge[]', en fin d'un
            # message de taille variable) : rien dans la structure, un bloc vide.
            # Avant, un « uint » de 0 octet.
            count, esize, kind = 1, 0, "other"
        else:
            count, esize = 1, fld.size or 0
            kind = _kind(fld, fld.scalar_type, self.char_unsigned)
        src = fld.atomic_value or fld          # std::atomic<Enum> : l'enum de sa valeur
        enum = self.enum_id(src) if src.enum_items and kind in ("enum", "uint") \
            and model.ENUM in (src.kind, src.elem_kind) else -1
        if fld.is_bitfield:
            unit = _bit_unit(off, fld)
            if unit is None or kind not in ("bool", "int", "uint", "enum"):
                add("field %d %d other %d %d 1 -1 -",
                    (idx, parent, off, ((fld.bit_offset or 0) + fld.bit_width + 7) // 8),
                    cxx, full, depth)
                return
            uoff, usize, ubit = unit
            add("field %d %d %s %d %d 1 %d %s",
                (idx, parent, kind, uoff, usize, enum, _unit(fld)), cxx, full, depth,
                "bits %d %d" % (ubit, fld.bit_width))
            return
        add("field %d %d %s %d %d %d %d %s",
            (idx, parent, kind, off, esize, count, enum, _unit(fld)), cxx, full, depth)


def _transparent(fld: model.Field) -> bool:
    """Noeud sans nom C++ : ses membres s'atteignent comme ceux de son parent."""
    return fld.kind == model.BASE or not fld.name


def _join(prefix: str, seg: str) -> str:
    return "%s.%s" % (prefix, seg) if prefix else seg


def _segment(fld: model.Field, off: int) -> str:
    """Segment de chemin d'un champ : son nom, ou un nom synthetique stable,
    non vide et sans espace pour un noeud qui n'en a pas.

    - classe de base : '<base:ns::Base>' (le type, espaces retires : un template
      'Foo<int, 3>' donne '<base:Foo<int,3>>') ;
    - union ou struct anonyme : '<union@8>', '<struct@8>', 8 etant son offset
      dans le canal, ce qui distingue deux unions anonymes d'un meme parent.
    """
    if fld.kind == model.BASE:
        name = (fld.qualified_type or fld.type_name or "?").lstrip(":")
        return "<base:%s>" % re.sub(r"\s+", "", name).replace(".", "_")
    if not fld.name:
        return "<%s@%d>" % ("union" if fld.kind == model.UNION else "struct", off)
    return fld.name


def _resolve_paths(rows) -> List[str]:
    """Choisit le chemin de chaque ligne (voir _Builder.fields) et les ecrit."""
    by_cxx = {}  # type: Dict[str, List[int]]
    for i, r in enumerate(rows):
        by_cxx.setdefault(r[1], []).append(i)
    paths = []
    for i, r in enumerate(rows):
        group = by_cxx[r[1]]
        if len(group) == 1:
            paths.append(r[1])
            continue
        depths = sorted(rows[j][3] for j in group)
        winner = depths[0] < depths[1] and r[3] == depths[0]
        paths.append(r[1] if winner else r[2])
    # Dernier recours, si deux chemins complets coincident encore (deux unions
    # anonymes au meme offset dans une union anonyme) : suffixe '#2', '#3'...
    seen = {}  # type: Dict[str, int]
    out = []
    for r, path in zip(rows, paths):
        n = seen.get(path, 0) + 1
        seen[path] = n
        if n > 1:
            path = "%s#%d" % (path, n)
        out.append("%s %s" % (r[0], path))
        if r[4]:
            out.append(r[4])
    return out


def _fnv1a64(text: str) -> int:
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def select_channels(variables: List[model.Variable], names: List[str]) -> List[model.Variable]:
    """Variables retenues comme canaux, dans l'ordre demande (toutes si vide)."""
    if not names:
        return [v for v in variables if not v.is_const]
    by_name = {}
    for v in variables:
        by_name[v.name] = v
        by_name[v.qualified_name] = v
    missing = [n for n in names if n not in by_name]
    if missing:
        raise ValueError("canaux introuvables dans les headers : %s" % ", ".join(missing))
    return [by_name[n] for n in names]


def _short_name(qualified: str) -> str:
    """Dernier segment d'un nom qualifie, hors des arguments de template :
    'ns::Box<ns::A, 8>' donne 'Box<ns::A, 8>' (split('::') donnait 'A, 8>')."""
    depth, start, i = 0, 0, 0
    while i < len(qualified):
        c = qualified[i]
        if c == "<":
            depth += 1
        elif c == ">":
            depth -= 1
        elif depth == 0 and qualified.startswith("::", i):
            start = i + 2
            i += 2
            continue
        i += 1
    return qualified[start:]


def select_types(structs: List[model.Struct], names: List[str]) -> List[model.Variable]:
    """Structures retenues comme canaux : pour le mode reseau, ou un message
    transporte une struct entiere et non une variable globale. Le canal porte
    le nom court du type ("TelemetryBroadcast")."""
    by_name = {st.name: st for st in structs}
    short = {}   # nom court -> noms qualifies
    for st in structs:
        short.setdefault(_short_name(st.name), []).append(st.name)
    for n, qualified in short.items():
        if n not in by_name and len(qualified) == 1:
            by_name[n] = by_name[qualified[0]]
    # Deux types de meme nom court dans deux namespaces : prendre le dernier vu
    # publierait silencieusement le mauvais layout.
    ambiguous = [n for n in names if n not in by_name and len(short.get(n, ())) > 1]
    if ambiguous:
        raise ValueError("nom ambigu, preciser le namespace : %s" % "; ".join(
            "%s (%s)" % (n, ", ".join(short[n])) for n in ambiguous))
    missing = [n for n in names if n not in by_name]
    if missing:
        raise ValueError("types introuvables dans les headers : %s" % ", ".join(missing))
    out = []
    for n in names:
        st = by_name[n]
        if st.size is None:
            raise ValueError("taille inconnue pour %s" % n)
        root = model.Field(name=n, type_name=st.name, kind=model.STRUCT, size=st.size,
                           qualified_type=st.name, children=st.fields)
        out.append(model.Variable(name=_short_name(n), qualified_name=st.name, field=root))
    return out


ENDIANS = ("little", "big")


def build(channels: List[model.Variable], endian: str = "little",
          char_unsigned: bool = False) -> Tuple[str, List[Tuple[model.Variable, int]], int, int]:
    """Texte du descripteur, offsets des canaux dans la trame, taille, schema.

    endian : l'ordre des octets des nombres DANS LE FLUX, que le header ne dit pas.
    'little' (defaut) : l'ordre des PC (x86, ARM), rien n'est ecrit. 'big' : un
    emetteur gros-boutiste (PowerPC, SPARC, ancien Motorola) ou un protocole en
    ordre reseau (htonl) ; la ligne 'endian big' le dit au lecteur.
    """
    if endian not in ENDIANS:
        raise ValueError("endian : little ou big attendu, recu %r" % endian)
    b = _Builder(char_unsigned)
    body = []  # type: List[str]
    placed = []
    offset = 0
    for cid, var in enumerate(channels):
        if var.field.size is None:
            raise ValueError("taille inconnue pour %s" % var.name)
        offset = (offset + FRAME_ALIGN - 1) // FRAME_ALIGN * FRAME_ALIGN
        fields = b.fields(var.field) if var.field.children else b.single(var)
        n_fields = sum(1 for line in fields if line.startswith("field "))
        body.append("channel %d %d %d %d %s" % (cid, offset, var.field.size, n_fields, var.name))
        body.extend(fields)
        placed.append((var, offset))
        offset += var.field.size
    frame_size = (offset + FRAME_ALIGN - 1) // FRAME_ALIGN * FRAME_ALIGN

    head = (["endian big"] if endian == "big" else []) + ["frame_size %d" % frame_size]
    for _key, (eid, cases) in sorted(b.enums.items(), key=lambda kv: kv[1][0]):
        head.append("enum %d %d %s" % (eid, len(cases), _key.lstrip(":")))
        head.extend("item %d %s" % (v, n) for v, n in cases)
    text = "\n".join(head + body + ["end"]) + "\n"
    schema = _fnv1a64(text)
    full = "rvndesc %d\nschema 0x%016X\n" % (FORMAT_VERSION, schema) + text
    return full, placed, frame_size, schema


def _publish_header(placed, frame_size: int, schema: int, headers: List[str]) -> str:
    lines = [
        "// GENERE PAR SCRY (scry raven), ne pas modifier.",
        "// Publication des canaux RAVEN, a compiler dans le systeme observe.",
        "#pragma once",
    ]
    lines += ['#include "%s"' % h for h in headers]
    lines += [
        "#include <raven/producer.h>",
        "#include <cstddef>",
        "#include <cstring>",
        "",
        "// Le layout compile doit etre celui que decrit le .rvndesc : sinon,",
        "// relancer 'scry raven'.",
    ]
    for var, _off in placed:
        lines.append('static_assert(sizeof(%s) == %d, "%s a change : relancer scry raven");'
                     % (var.qualified_name, var.field.size, var.name))
        for leaf in _leaves(var.field):
            member = leaf.access_path.split(".", 1)[1] if "." in leaf.access_path else ""
            if member and leaf.access == "public" and not leaf.is_bitfield:
                lines.append("static_assert(offsetof(decltype(%s), %s) == %d, \"%s\");"
                             % (var.qualified_name, member, leaf.abs_offset - var.field.abs_offset,
                                leaf.access_path))
    lines += [
        "",
        "namespace raven_gen {",
        "",
        "constexpr unsigned long long kSchemaHash = 0x%016XULL;" % schema,
        "constexpr unsigned kFrameSize = %d;" % frame_size,
        "",
        "// Ouvre l'anneau de memoire partagee 'name' (cree par le systeme observe).",
        "inline bool open(raven::Producer& p, const char* name, unsigned slots = 64) {",
        "    return p.create(name, kSchemaHash, kFrameSize, slots);",
        "}",
        "",
        "// A appeler en fin de cycle : copie chaque canal dans une trame, puis la publie.",
        "inline void publish(raven::Producer& p) {",
        "    unsigned char* f = p.begin_frame();",
    ]
    for var, off in placed:
        lines.append("    std::memcpy(f + %d, &%s, sizeof(%s));"
                     % (off, var.qualified_name, var.qualified_name))
    lines += ["    p.end_frame();", "}", "", "} // namespace raven_gen", ""]
    return "\n".join(lines)


def _leaves(fld: model.Field):
    stack = [fld]
    while stack:
        f = stack.pop()
        if f.children:
            stack.extend(reversed(f.children))
        elif f is not fld and not f.is_static:
            yield f


def generate(variables: List[model.Variable], names: List[str], out_dir: str,
             desc_name: str, include_headers: List[str],
             structs: Optional[List[model.Struct]] = None,
             type_names: Optional[List[str]] = None,
             endian: str = "little", char_unsigned: bool = False) -> List[str]:
    """Ecrit le .rvndesc, et la glue du systeme observe s'il y a des variables.

    Sans type_names, les canaux sont les variables globales (toutes si 'names'
    est vide). Avec type_names, ce sont ces structures, suivies des variables
    explicitement demandees dans 'names'.
    """
    if type_names:
        typed = select_types(structs or [], type_names)
        globals_ = select_channels(variables, names) if names else []
    else:
        typed, globals_ = [], select_channels(variables, names)
    channels = globals_ + typed
    if not channels:
        raise ValueError("aucune variable globale ni aucun type a publier")
    text, placed, frame_size, schema = build(channels, endian, char_unsigned)
    placed = [(v, off) for v, off in placed if v not in typed]
    os.makedirs(out_dir, exist_ok=True)
    desc_path = os.path.join(out_dir, desc_name + ".rvndesc")
    with open(desc_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if not placed:                     # que des types : rien a publier par SHM
        return [desc_path]
    pub_path = os.path.join(out_dir, "raven_publish.gen.h")
    with open(pub_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_publish_header(placed, frame_size, schema, include_headers))
    return [desc_path, pub_path]
