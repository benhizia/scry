"""Generation du C++ d'introspection a partir du modele, via Jinja.

Trois choses sont emises :

  1. des static_assert sur sizeof et offsetof. Le modele vient de castxml, le
     code compile vient de MSVC. Si les deux ABI divergent, la compilation
     casse au lieu de produire un visualiseur qui lit n'importe quoi ;
  2. des fonctions de rendu ImGui qui lisent par offset depuis un pointeur
     d'octets. Elles n'ont pas besoin du type reel, donc elles fonctionnent
     aussi bien sur une instance locale que sur un bloc recu par memoire
     partagee ou par le reseau ;
  3. les fonctions de lecture par offset, seules dans leur header : elles
     servent sans ImGui, donc dans n'importe quel programme.
"""

import os
import re
from collections import Counter
from importlib.resources import files
from typing import Dict, List, Optional

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from scry import model
from scry.config import Config, load_config
from scry.runtime import memory


def _cpp_identifier(name: str) -> str:
    out = "".join(c if (c.isalnum() or c == "_") else "_" for c in name)
    if not out or out[0].isdigit():
        out = "_" + out
    return out


def _element(fld: model.Field) -> Optional[model.Field]:
    """L'element type d'un tableau que l'on ouvre, au debut du tableau. Pas un char[50], qui se
    lit comme un texte : memes regles que l'IHM Python (scry.ui.tree)."""
    if fld.kind != model.ARRAY or fld.elem_type == "char" or not (fld.array_len and fld.size):
        return None
    return memory.element(fld, 0)


def field_context(fld: model.Field) -> Dict:
    """Vue plate d'un champ, prete a etre consommee par le template."""
    # std::atomic<T> se lit comme un T a la meme place (load() n'est pas possible : le
    # visualiseur lit des octets, pas l'objet).
    value = fld.atomic_value or fld
    fmt = model.printf_for(value.scalar_type, value.size)
    is_char_array = fld.kind == model.ARRAY and fld.elem_type in (
        "char", "signed char", "unsigned char")

    ctx = {
        "name": fld.name,
        "label": fld.label(),
        "type": fld.type_name,
        # Type lu par read_at (celui de la valeur d'un atomic) : le type reel, pas l'alias. Le nom
        # d'un alias interne a la STL (_Hashtable<..., std::hash<string>, ...>::size_type) sort
        # abrege de castxml, et ne se recompile pas.
        "read_type": value.scalar_type,
        "kind": fld.kind,
        "offset": fld.offset,          # relatif au parent, utilise par le template
        "abs_offset": fld.abs_offset,  # depuis la racine, utilise par l'UI et le SHM
        "size": fld.size,
        "access_path": fld.access_path,
        "array_len": fld.array_len,
        "elem_type": fld.elem_type,
        "bit_width": fld.bit_width,
        "bit_offset": fld.bit_offset,
        "bit_signed": fld.is_bitfield and fld.bits_signed,
        "bit_bool": fld.is_bitfield and model.canonical_type(fld.scalar_type) == "bool",
        "enum_values": list(fld.enum_values),
        "is_static": fld.is_static,
        "is_anonymous": fld.is_anonymous,
        "truncated": fld.truncated,
        "doc": fld.doc,
        "is_char_array": is_char_array,
        "printf_fmt": fmt[0] if fmt else None,
        "printf_expr": fmt[1] if fmt else None,
        "color": "detail::" + _KIND_COLORS.get(fld.kind, "kColorDefault"),
        "qualified_type": fld.qualified_type,
        "enum_type": fld.enum_type,
        "enum_cases": model.enum_cases(fld) if fld.kind == model.ENUM else [],
        "enum_unsigned": fld.enum_unsigned,
    }
    # Tableau : son element type, lu a un pas pres pour chaque indice. 'has_text' dit si la
    # valeur s'ecrit sur une ligne : pas celle d'une structure, donc pas non plus d'un tableau
    # de structures.
    elem = _element(fld)
    ctx["element"] = field_context(elem) if elem is not None else None
    ctx["stride"] = fld.size // fld.array_len if elem is not None else 0
    ctx["has_text"] = (is_char_array or fld.kind in (model.POINTER, model.ENUM)
                       or fld.is_bitfield or fmt is not None
                       or (elem is not None and ctx["element"]["has_text"]))
    # Lignes du tree-table : membres et trous de padding, dans l'ordre des
    # offsets, comme dans l'IHM Python.
    ctx["rows"] = [] if elem is not None else _rows(
        fld.children, fld.size, fld.abs_offset,
        with_holes=model.shows_holes(fld), vptr=fld.is_polymorphic)
    ctx["children"] = [r for r in ctx["rows"] if r["kind"] != "padding"]
    return ctx


_KIND_COLORS = {
    model.FUNDAMENTAL: "kColorFundamental",
    model.ENUM: "kColorEnum",
    model.POINTER: "kColorPointer",
    model.ARRAY: "kColorArray",
    model.UNION: "kColorUnion",
    model.BASE: "kColorBase",
}


def _rows(fields, size, base_abs: int, with_holes: bool, vptr: bool = False) -> List[Dict]:
    out = []
    for _, fld, hole in model.layout_items(list(fields), size, with_holes):
        if hole is None:
            out.append(field_context(fld))
            continue
        start, end = hole
        out.append({
            "kind": "padding",
            "label": model.hole_label(start, end, vptr and start == 0),
            "offset": start,
            "abs_offset": base_abs + start,
            "size": end - start,
        })
    return out


# Dimensions restantes dans l'ecriture d'un element : 'int [3][4]'.
_DIMS = re.compile(r"\s*\[(\d+)\]")


def _checkable(f: model.Field) -> bool:
    return (bool(f.name) and not f.is_static and not f.is_bitfield and not f.is_anonymous
            and f.access == "public" and f.kind != model.BASE)


def _offsetof_targets(fields, inherited: bool = True):
    """Membres verifiables par offsetof sur la racine, avec leur offset absolu.

    Les membres publics des bases publiques non virtuelles sont compris :
    offsetof(Derivee, membre_herite) donne l'offset du membre dans la
    derivee, et verifie donc au passage l'offset de la base. Un nom present
    deux fois, masque par la derivee ou herite de deux bases, est ambigu :
    on l'ecarte.
    """
    found = []

    def visit(level):
        for f in level:
            if f.kind == model.BASE:
                if inherited and f.access == "public" and not f.truncated:
                    visit(f.children)
            elif _checkable(f):
                found.append(f)

    visit(fields)
    names = Counter(f.name for f in found)
    return [f for f in found if names[f.name] == 1]


def _nature(fld: model.Field) -> Dict[str, str]:
    """Ce que le compilateur doit trouver derriere un membre, dimensions retirees.

    'scalar' : le type fondamental a comparer, vide pour une enum, un pointeur ou une
    structure ; 'nature' : ce que dit le message.
    """
    kind = fld.elem_kind if fld.kind == model.ARRAY else fld.kind
    if kind in (model.ENUM, model.POINTER):
        return {"nature": kind, "scalar": ""}
    if kind != model.FUNDAMENTAL:
        return {"nature": "", "scalar": ""}
    written = _DIMS.sub("", fld.elem_type or "") if fld.kind == model.ARRAY else fld.scalar_type
    scalar = model.canonical_type(written, model.element_size(fld))
    if scalar not in model.PRINTF_FORMATS:      # type inconnu : la taille seule est verifiee
        return {"nature": "", "scalar": ""}
    return {"nature": model.FUNDAMENTAL, "scalar": scalar}


def _member_check(fld: model.Field) -> Dict:
    """Ce qu'abi_checks.h.j2 verifie d'un membre : place, taille, dimensions, type."""
    dims = []
    if fld.kind == model.ARRAY and fld.array_len and fld.size:
        dims = [fld.array_len] + [int(d) for d in _DIMS.findall(fld.elem_type or "")]
    # Une reference peut-etre : cl ne sait pas en donner l'offsetof.
    address = fld.kind in (model.POINTER, model.UNKNOWN)
    return dict(_nature(fld), address=address, member=fld.name, offset=fld.abs_offset,
                size=fld.size, dims=dims)


def _identifiers(names: List[str]) -> Dict[str, str]:
    """Identifiant C++ de chaque nom, sans collision : 'a::b' et 'a__b' donnaient
    tous deux abi_a__b (redefinition). Le second recoit un suffixe : a__b_2."""
    out, seen = {}, set()
    for name in names:
        if name in out:
            continue
        base = ident = _cpp_identifier(name)
        k = 2
        while ident in seen:
            ident = "%s_%d" % (base, k)
            k += 1
        seen.add(ident)
        out[name] = ident
    return out


def struct_context(struct_info: model.Struct, cfg: Config,
                   ident: Optional[str] = None) -> Dict:
    # offsetof n'est fiable que sur les membres de premier niveau non statiques
    # et non champs de bits, et n'est permis hors de la classe que sur un
    # membre public : on ne genere des assertions que pour ceux-la. Les
    # membres non publics restent couverts par sizeof et par les offsets des
    # membres publics qui les suivent.
    checks = [_member_check(f) for f in _offsetof_targets(
        struct_info.fields, cfg.get_bool("codegen", "abi_inherited", True))]

    ident = ident or _cpp_identifier(struct_info.name)
    return {
        "name": struct_info.name,
        "func": "draw_%s" % ident,
        # offsetof est une macro : la virgule de RingBuffer<T, 8> couperait son
        # premier argument en deux. Les assertions passent par cet alias.
        "alias": "abi_%s" % ident,
        "layout_hash": "0x%016X" % struct_info.layout_hash,
        "kind": struct_info.kind,
        "size": struct_info.size,
        "align": struct_info.align,
        "padding": struct_info.padding_bytes(),
        "is_polymorphic": struct_info.is_polymorphic,
        "inline_constructible": struct_info.inline_constructible,
        "doc": struct_info.doc,
        "abi_checks": checks,
        "fields": [field_context(f) for f in struct_info.fields],
        "rows": _rows(struct_info.fields, struct_info.size, 0, with_holes=True,
                      vptr=struct_info.is_polymorphic),
    }


def source_headers(structs: List[model.Struct], cfg: Optional[Config] = None,
                   header=None) -> List[str]:
    """Headers a inclure dans le C++ genere, ordre stable.

    Chaque Struct connait le header dont elle vient : c'est la source fiable
    en multi-fichiers. Le parametre header (chaine ou liste, comme -H) et
    [paths] header ne servent que de repli pour un modele sans origine.

    Un header sous un dossier de [castxml] include_paths s'ecrit relativement a
    ce dossier ('a/types.h'), sinon par son nom court. Deux headers differents
    de meme nom court hors de tout include dir ('a/types.h' et 'b/types.h')
    se confondaient : le second s'ecrit alors en chemin absolu.
    """
    paths = [s.header for s in structs if s.header]
    if not paths:
        if isinstance(header, (list, tuple)):
            paths = [str(h) for h in header]
        elif header:
            paths = [str(header)]
        elif cfg is not None and cfg.header:
            paths = [str(cfg.header)]

    include_dirs = [os.path.abspath(d) for d in (cfg.include_paths if cfg is not None else [])]
    # Le dossier le plus profond d'abord : le chemin relatif le plus court.
    include_dirs.sort(key=len, reverse=True)
    out, origin = [], {}   # type: List[str], Dict[str, str]
    for path in paths:
        full = os.path.abspath(path)
        name = os.path.basename(path)
        for d in include_dirs:
            if full.startswith(d.rstrip(os.sep) + os.sep):
                name = os.path.relpath(full, d).replace(os.sep, "/")
                break
        if not name:
            continue
        if name in origin and origin[name] != full:
            name = full.replace(os.sep, "/")
        if name not in origin:
            origin[name] = full
            out.append(name)
    return out


def build_context(structs: List[model.Struct], cfg: Optional[Config] = None,
                  header=None) -> Dict:
    cfg = cfg or load_config()
    idents = _identifiers([s.name for s in structs])
    return {
        "namespace": cfg.cpp_namespace,
        "source_headers": source_headers(structs, cfg, header),
        "abi_header": cfg.abi_header,
        "read_header": cfg.read_header,
        "read_guard": "%s_READ_GENERATED_H" % _cpp_identifier(cfg.cpp_namespace).upper(),
        "cl_flags": cfg.cl_flags,
        "emit_abi_checks": cfg.emit_abi_checks,
        # Memes limites que l'IHM Python : resume d'un tableau, et tableau ouvert.
        "max_shown": memory.MAX_SHOWN,
        "max_elements": memory.MAX_ELEMENTS,
        "compiler": cfg.compiler,
        "arch": cfg.arch,
        "std": cfg.std,
        "structs": [struct_context(s, cfg, idents[s.name]) for s in structs],
    }


def _templates_dir() -> str:
    """Les templates voyagent avec le paquet.

    Resolution par importlib.resources et jamais par rapport au repertoire
    courant : c'est ce qui permet de lancer 'scry gen' depuis n'importe ou, et
    de faire fonctionner le paquet une fois installe depuis un wheel.
    """
    return str(files("scry.codegen") / "templates")


def render(structs: List[model.Struct], cfg: Optional[Config] = None,
           template_name: str = "introspection.h.j2", header: Optional[str] = None) -> str:
    cfg = cfg or load_config()
    return render_template(template_name, build_context(structs, cfg, header))


def render_template(template_name: str, context: Dict) -> str:
    """Rend un template du paquet avec un contexte deja construit."""
    return environment().get_template(template_name).render(**context)


def environment() -> Environment:
    """Environnement Jinja commun a tous les templates de Scry."""
    env = Environment(
        loader=FileSystemLoader(_templates_dir()),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    # Chaine litterale C++ : les noms de type ne contiennent normalement ni
    # guillemet ni antislash, mais un header tiers n'offre aucune garantie.
    env.filters["cstr"] = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')
    # Commentaire C++ d'une ligne : un antislash final prolongerait le
    # commentaire sur la ligne suivante du code genere.
    env.filters["ccomment"] = lambda s: " ".join(str(s).split()).rstrip("\\ ")
    return env


def _write(cfg: Config, name: str, text: str) -> str:
    out_dir = cfg.output_dir
    os.makedirs(str(out_dir), exist_ok=True)
    out_path = os.path.join(str(out_dir), name)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return out_path


def generate_abi(structs: List[model.Struct], cfg: Optional[Config] = None,
                 header=None) -> str:
    """Ecrit le header d'assertions ABI seul. Retourne son chemin.

    Sans ImGui ni code : c'est le fichier a inclure dans le build de
    l'application cible, et celui que compile 'scry verify'.
    """
    cfg = cfg or load_config()
    return _write(cfg, cfg.abi_header,
                  render(structs, cfg, "abi_checks.h.j2", header=header))


def generate(structs: List[model.Struct], cfg: Optional[Config] = None,
             header=None) -> str:
    """Ecrit le header ImGui et ceux qu'il inclut : les fonctions de lecture
    et, si emit_abi_checks, les assertions ABI. Retourne le chemin du header ImGui."""
    cfg = cfg or load_config()
    _write(cfg, cfg.read_header, render(structs, cfg, "read.h.j2", header=header))
    if cfg.emit_abi_checks:
        generate_abi(structs, cfg, header=header)
    return _write(cfg, cfg.output_header, render(structs, cfg, header=header))


def dump_json(structs: List[model.Struct], path: str, cfg: Optional[Config] = None,
              headers: Optional[List[str]] = None) -> str:
    """Export du modele. Utile pour alimenter un autre outil, diffuser l'ABI,
    ou servir de reference a 'scry diff'.

    Le document porte la plateforme qui l'a produit, voir scry.diff.document.
    """
    import json

    from scry import diff
    cfg = cfg or load_config()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(diff.document(structs, cfg, headers), fh, indent=2, ensure_ascii=False)
    return path
