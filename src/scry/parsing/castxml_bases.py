"""Ce que castxml sait et que pygccxml ne lit pas : offsets des bases, enums, char16_t.

CLASSES DE BASE
---------------

castxml ecrit, sous chaque Struct ou Class, un element par classe de base :

    <Struct id="_11" name="Multi" bases="_8 _9" size="192" align="64">
      <Base type="_8" access="public" virtual="0" offset="0"/>
      <Base type="_9" access="public" virtual="0" offset="16"/>
    </Struct>

pygccxml n'en retient que l'attribut 'bases', herite du format gccxml : il
perd l'offset de chaque base, et lit toutes les bases comme non virtuelles.
Sans ces offsets, impossible de placer les membres herites.

Ce module enveloppe le scanner SAX de pygccxml pour recueillir ces elements
et les attacher a la declaration de classe, dans l'ordre de l'attribut
'bases', qui est aussi celui de hierarchy_info_t dans cls.bases. Les donnees
voyagent avec la declaration, donc aussi dans le cache pygccxml.

TYPE SOUS-JACENT DES ENUMS
--------------------------
Il dit si une enum se lit avec un signe. castxml ne l'ecrit que dans son format recent
(--castxml-output=1), pas dans celui de gccxml. pygccxml accepte ce format, mais deux de ses
nouveautes le genent : les noeuds ElaboratedType ('std::uint32_t' et '::uint32_t' deviennent
deux noeuds qui cachent le typedef a remove_alias) et les commentaires, qu'il relit dans les
fichiers avec l'encodage du poste. On les ecarte du XML avant qu'il ne le lise : il retrouve
alors ce qu'il lisait avant, le type des enums en plus.

CARACTERES UNICODE
------------------
char8_t, char16_t et char32_t manquent a la table des types fondamentaux de pygccxml : un
membre de ces types n'avait ni nature ni taille.

Seul le parsing touche a ce module, comme a pygccxml.
"""

import io
import re
import xml.etree.ElementTree as ElementTree
from typing import List, NamedTuple, Optional

from pygccxml import declarations
from pygccxml.parser import etree_scanner as _etree_scanner
from pygccxml.parser import scanner as _scanner

ATTRIBUTE = "_scry_base_layout"
ENUM_ATTRIBUTE = "_scry_underlying"
_CLASS_ELEMENTS = ("Struct", "Class", "Union")

_ELABORATED = re.compile(rb'\s*<ElaboratedType id="(_\d+)"[^>]*? type="(_\w+)"[^>]*/>')
_REFERENCE = re.compile(rb'"(_\d+)"')
_COMMENTS = re.compile(rb' comment="[^"]*"|\s*<Comment [^>]*/>')


class wchar_t(declarations.fundamental_t):
    """char8_t, char16_t ou char32_t. Le nom de la classe compte : les visiteurs de pygccxml
    cherchent 'visit_wchar', et ces caracteres se traitent comme wchar_t."""

    def __init__(self, name):
        declarations.fundamental_t.__init__(self, name)


def simplify(text: bytes) -> bytes:
    """Le XML de castxml sans ses noeuds ElaboratedType ni ses commentaires."""
    targets = dict(_ELABORATED.findall(text))
    text = _COMMENTS.sub(b"", _ELABORATED.sub(b"", text))

    def follow(match):
        name, seen = match.group(1), 0
        while name in targets and seen < 100:
            name, seen = targets[name], seen + 1
        return b'"' + name + b'"'

    return _REFERENCE.sub(follow, text) if targets else text


class BaseLayout(NamedTuple):
    offset: Optional[int]   # en octets, None pour une base virtuelle
    is_virtual: bool


class PygccxmlIncompatible(RuntimeError):
    pass


def declarations_of(scanner) -> dict:
    """Table id -> declaration du scanner de pygccxml : un attribut prive. S'il disparait
    (autre version de pygccxml), on echoue franchement : en silence, toutes les classes de
    base perdraient leur offset et leurs membres seraient marques « offset »."""
    decls = getattr(scanner, "_scanner_t__declarations", None)
    if not isinstance(decls, dict):
        import pygccxml
        raise PygccxmlIncompatible(
            "pygccxml %s : le scanner n'a plus l'attribut prive qu'utilise Scry pour lire les "
            "classes de base (voir scry/parsing/castxml_bases.py) ; installer pygccxml<4"
            % getattr(pygccxml, "__version__", "?"))
    return decls


def install():
    """Idempotent : n'enveloppe le scanner qu'une fois."""
    cls = _scanner.scanner_t
    if getattr(cls, "_scry_bases_installed", False):
        return
    for char in ("char8_t", "char16_t", "char32_t"):
        declarations.FUNDAMENTAL_TYPES.setdefault(char, wchar_t(char))
    original_start = cls.startElement
    original_end = cls.endElement

    def startElement(self, name, attrs):
        original_start(self, name, attrs)
        if name in _CLASS_ELEMENTS:
            self._scry_class = declarations_of(self).get(attrs.get("id"))
            if self._scry_class is not None:
                setattr(self._scry_class, ATTRIBUTE, [])
        elif name == "Base":
            current = getattr(self, "_scry_class", None)
            if current is None:
                return
            virtual = attrs.get("virtual", "0") == "1"
            offset = attrs.get("offset")
            getattr(current, ATTRIBUTE).append(BaseLayout(
                None if virtual or offset is None else int(offset), virtual))
        elif name == "Enumeration":
            decl = declarations_of(self).get(attrs.get("id"))
            if decl is not None and attrs.get("type"):
                self._scry_enums.append((decl, attrs.get("type")))
        elif name in ("Typedef", "FundamentalType", "CvQualifiedType"):
            # 'enum class E : uint8_t' cite le typedef : on le suit jusqu'au type fondamental.
            self._scry_names[attrs.get("id")] = (attrs.get("type"), attrs.get("name", ""))

    def endElement(self, name):
        original_end(self, name)
        if name in _CLASS_ELEMENTS:
            self._scry_class = None

    def read(self):
        self._scry_enums, self._scry_names = [], {}
        with open(self.xml_file, "rb") as f:
            text = simplify(f.read())
        for event, elem in ElementTree.iterparse(io.BytesIO(text), events=("start", "end")):
            if event == "start":
                self.startElement(elem.tag, elem.attrib)
            else:
                self.endElement(elem.tag)
                elem.clear()
        self.endDocument()
        for decl, type_id in self._scry_enums:
            target, name = type_id, ""
            for _ in range(100):
                if target is None or target not in self._scry_names:
                    break
                target, name = self._scry_names[target]
            setattr(decl, ENUM_ATTRIBUTE, name if target is None else "")
        self._scry_enums, self._scry_names = [], {}

    cls.startElement = startElement
    cls.endElement = endElement
    # C'est cette sous-classe, et sa propre methode read, que lit source_reader.
    _etree_scanner.ietree_scanner_t.read = read
    cls._scry_bases_installed = True


def underlying_type(enum_decl) -> str:
    """Type fondamental sous-jacent d'une enum, "" si castxml ne l'a pas donne."""
    return getattr(enum_decl, ENUM_ATTRIBUTE, "") or ""


def base_layout(cls) -> List[BaseLayout]:
    """Une entree par element de cls.bases, [] si castxml n'a rien donne."""
    layout = getattr(cls, ATTRIBUTE, None) or []
    if len(layout) != len(getattr(cls, "bases", [])):
        return []
    return list(layout)
