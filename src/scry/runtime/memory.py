"""Lecture de valeurs a partir d'un buffer memoire et des offsets du modele.

C'est la maquette Python de ce que fera plus tard le C++ genere : le modele
fournit un offset absolu et une taille, la source fournit des octets, et on
decode. La meme structure de code s'appliquera a une memoire partagee ou a un
flux reseau, seule la source change.

Attention, l'hypothese qui rend tout cela valide : les offsets viennent de
castxml, donc de l'ABI de la cible declaree dans scry.ini. Si l'application qui
produit les octets est compilee avec une autre architecture, un autre packing
ou un autre compilateur, les offsets ne correspondent plus. Le code C++ genere
inclut des static_assert pour transformer ce risque silencieux en erreur de
compilation.
"""

import struct
from typing import Optional

from scry import model

# Type fondamental C++ -> format struct, en little-endian explicite.
STRUCT_FORMATS = {
    "bool": "?",
    "char": "c",
    "signed char": "b",
    "unsigned char": "B",
    "short int": "h",
    "short unsigned int": "H",
    "int": "i",
    "unsigned int": "I",
    "long int": "l",
    "long unsigned int": "L",
    "long long int": "q",
    "long long unsigned int": "Q",
    "float": "f",
    "double": "d",
}


# long et unsigned long n'ont pas de taille fixe : 4 octets sous Windows (LLP64),
# 8 sous Linux et macOS (LP64). En mode '<', struct leur donne toujours 4 octets :
# on choisit donc le format d'apres la taille que castxml a vue.
_SIZED_LONG = {("l", 8): "q", ("L", 8): "Q", ("l", 4): "i", ("L", 4): "I"}


# Caracteres larges, lus comme leur code : wchar_t a 2 octets non signes sous Windows, 4 signes
# ailleurs ; char16_t et char32_t sont non signes, char8_t aussi.
_WIDE = {("wchar_t", 2): "H", ("wchar_t", 4): "i", ("char8_t", 1): "B",
         ("char16_t", 2): "H", ("char32_t", 4): "I"}


def struct_format(type_name: str, size: Optional[int]) -> Optional[str]:
    """Format struct (sans '<') d'un type fondamental de cette taille, ou None."""
    canon = model.canonical_type(type_name, size)
    if (canon, size) in _WIDE:
        return _WIDE[(canon, size)]
    fmt = STRUCT_FORMATS.get(canon)
    return _SIZED_LONG.get((fmt, size), fmt)


class MemorySource(object):
    """Interface minimale d'une source d'octets."""

    def read(self, offset: int, size: int) -> Optional[bytes]:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        return True


class BufferSource(MemorySource):
    """Source triviale sur un bytes ou bytearray en memoire."""

    def __init__(self, buffer: bytes):
        self.buffer = buffer

    def read(self, offset: int, size: int) -> Optional[bytes]:
        if offset < 0 or offset + size > len(self.buffer):
            return None
        return bytes(self.buffer[offset:offset + size])


def decode(source: MemorySource, field: model.Field) -> Optional[str]:
    """Valeur lisible d'un champ, ou None si non decodable."""
    if source is None or field.size is None or field.is_static:
        return None
    if field.atomic_value is not None:      # std::atomic<T> : un T a la meme place
        return decode(source, field.atomic_value)

    # Champ de bits : abs_offset est l'octet de son premier bit, bit_offset le bit dans cet
    # octet. On lit les seuls octets qui le contiennent (lire la taille du type deborderait
    # de la struct pour le dernier champ), puis on extrait ses bits, signe etendu pour un
    # type signe : -3 sur 5 bits se lit -3, pas 29. Verifie contre le compilateur (A3).
    if field.is_bitfield:
        shift = field.bit_offset or 0
        width = field.bit_width
        raw = source.read(field.abs_offset, (shift + width + 7) // 8)
        if raw is None:
            return None
        value = (int.from_bytes(raw, "little") >> shift) & ((1 << width) - 1)
        if struct_format(field.scalar_type, field.size) == "?":
            return "true" if value else "false"
        if field.bits_signed and value >> (width - 1):
            value -= 1 << width
        return _enum_text(field, value) if field.kind == model.ENUM else str(value)

    if field.kind == model.POINTER:
        raw = source.read(field.abs_offset, field.size)
        if raw is None:
            return None
        return "0x%016X" % int.from_bytes(raw, "little")

    if field.kind == model.ENUM:
        raw = source.read(field.abs_offset, field.size)
        if raw is None:
            return None
        return _enum_text(field, int.from_bytes(raw, "little", signed=not field.enum_unsigned))

    # Cas tres frequent dans les headers tiers : char[N] utilise comme chaine.
    if field.kind == model.ARRAY and field.elem_type in ("char", "signed char", "unsigned char"):
        raw = source.read(field.abs_offset, field.size)
        if raw is None:
            return None
        text = raw.split(b"\x00", 1)[0]
        return '"%s"' % text.decode("utf-8", errors="replace")

    if field.kind == model.FUNDAMENTAL:
        fmt = struct_format(field.scalar_type, field.size)
        if fmt is None:
            return None
        raw = source.read(field.abs_offset, struct.calcsize("<" + fmt))
        if raw is None:
            return None
        value = struct.unpack("<" + fmt, raw)[0]
        # Memes chaines que le C++ genere (model.PRINTF_FORMATS).
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, bytes):
            return repr(value.decode("latin-1"))
        if isinstance(value, float):
            return "%.6g" % value
        return str(value)

    return None


def _enum_text(field: model.Field, value: int) -> str:
    # Valeurs reelles de l'enum, pas un index : 'Fast = 10' se lit Fast.
    name = model.enum_name(field, value)
    return "%s (%d)" % (name, value) if name is not None else str(value)


def make_demo_buffer(struct_info: model.Struct) -> bytes:
    """Buffer de demonstration : motif reconnaissable a la taille de la structure."""
    size = struct_info.size or 0
    return bytes((i * 7 + 3) % 251 for i in range(size))
