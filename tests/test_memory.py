"""Tests du decodage memoire.

BufferSource suffit : la meme fonction decode() sert ensuite sur une
ShmChannelSource (runtime/shm.py), l'interface etant identique. Aucun castxml requis.
"""

import struct as _struct

from scry import model
from scry.model import Field, Struct
from scry.runtime import memory


def field(name, offset, size, **kw):
    kw.setdefault("type_name", "int")
    kw.setdefault("kind", model.FUNDAMENTAL)
    return Field(name=name, type_name=kw.pop("type_name"), kind=kw.pop("kind"),
                 offset=offset, abs_offset=offset, size=size, **kw)


def src(payload):
    return memory.BufferSource(payload)


# ---------------------------------------------------------------------------
# BufferSource : bornes
# ---------------------------------------------------------------------------

def test_read_dans_les_bornes():
    assert src(b"\x01\x02\x03\x04").read(1, 2) == b"\x02\x03"


def test_read_hors_bornes_retourne_none():
    s = src(b"\x01\x02")
    assert s.read(0, 3) is None
    assert s.read(-1, 1) is None


def test_read_exactement_a_la_limite():
    assert src(b"\x01\x02").read(0, 2) == b"\x01\x02"


# ---------------------------------------------------------------------------
# Scalaires
# ---------------------------------------------------------------------------

def test_decode_int_signe():
    assert memory.decode(src(_struct.pack("<i", -42)), field("a", 0, 4)) == "-42"


def test_decode_double():
    payload = _struct.pack("<d", 3.5)
    assert memory.decode(src(payload), field("d", 0, 8, type_name="double")) == "3.5"


def test_decode_bool():
    assert memory.decode(src(b"\x01"), field("b", 0, 1, type_name="bool")) == "true"
    # Typedef de <cstdint> tel que le rend pygccxml.
    assert memory.decode(src(b"\x2a" + b"\x00" * 7),
                         field("t", 0, 8, type_name="::uint64_t")) == "42"


def test_decode_respecte_l_offset():
    payload = b"\x00" * 8 + _struct.pack("<i", 7)
    assert memory.decode(src(payload), field("a", 8, 4)) == "7"


def test_decode_buffer_trop_court_retourne_none():
    assert memory.decode(src(b"\x01\x02"), field("a", 0, 4)) is None


def test_decode_type_non_fondamental_connu_retourne_none():
    assert memory.decode(src(b"\x00" * 8), field("s", 0, 8, kind=model.STRUCT,
                                                 type_name="Inner")) is None


# ---------------------------------------------------------------------------
# Cas que le README signale comme couteux
# ---------------------------------------------------------------------------

def test_decode_statique_retourne_none():
    """Un membre statique n'est pas dans l'instance : son offset ne veut rien dire."""
    assert memory.decode(src(_struct.pack("<i", 5)),
                         field("n", 0, 4, is_static=True)) is None


def test_decode_char_array_comme_chaine():
    payload = b"Bonjour\x00" + b"\xff" * 8
    fld = field("nom", 0, 16, kind=model.ARRAY, array_len=16, elem_type="char")
    assert memory.decode(src(payload), fld) == '"Bonjour"'


def test_decode_char_array_sans_terminateur():
    fld = field("nom", 0, 4, kind=model.ARRAY, array_len=4, elem_type="char")
    assert memory.decode(src(b"abcd"), fld) == '"abcd"'


def test_decode_bitfield_extrait_les_bits():
    # 0b1101 dans le premier octet : largeur 2 a partir du bit 1 -> 0b10 = 2.
    fld = field("f", 0, 4, type_name="unsigned int", bit_width=2, bit_offset=1)
    assert memory.decode(src(_struct.pack("<I", 0b1101)), fld) == "2"


def test_decode_bitfield_signe_etend_le_signe():
    # Les memes bits dans un 'int f : 2' : signe en C++ (MSVC, GCC), donc -2.
    fld = field("f", 0, 4, bit_width=2, bit_offset=1)
    assert memory.decode(src(_struct.pack("<I", 0b1101)), fld) == "-2"


def test_decode_bitfield_au_bit_zero():
    fld = field("f", 0, 4, type_name="unsigned int", bit_width=1, bit_offset=0)
    assert memory.decode(src(_struct.pack("<I", 0b1101)), fld) == "1"


def test_decode_bitfield_ne_deborde_pas_de_la_struct():
    # Dernier champ d'une struct de 4 octets : son premier bit est dans l'octet 3. Lire
    # 4 octets a partir de la depasserait la fin ; on ne lit que l'octet qui le contient.
    fld = field("f", 3, 4, type_name="unsigned int", bit_width=6, bit_offset=2)
    assert memory.decode(src(bytes([0, 0, 0, 0b10110100])), fld) == str(0b101101)


def test_decode_bitfield_booleen():
    fld = field("f", 0, 1, type_name="bool", bit_width=1, bit_offset=3)
    assert memory.decode(src(bytes([0b1000])), fld) == "true"


def test_decode_enum_nomme_la_valeur():
    fld = field("e", 0, 4, kind=model.ENUM, type_name="Couleur",
                enum_values=["ROUGE", "VERT", "BLEU"])
    assert memory.decode(src(_struct.pack("<i", 2)), fld) == "BLEU (2)"


def test_decode_enum_hors_plage_reste_numerique():
    fld = field("e", 0, 4, kind=model.ENUM, type_name="Couleur",
                enum_values=["ROUGE"])
    assert memory.decode(src(_struct.pack("<i", 9)), fld) == "9"


def test_decode_enum_valeurs_reelles_non_contigues():
    # Fast = 10 : l'ancien decodage par index aurait rendu "10".
    fld = field("e", 0, 1, kind=model.ENUM, type_name="Vitesse",
                enum_items=[("Off", 0), ("Fast", 10)])
    assert memory.decode(src(b"\x0a"), fld) == "Fast (10)"
    assert memory.decode(src(b"\x03"), fld) == "3"


def test_decode_pointeur_en_hexadecimal():
    fld = field("p", 0, 8, kind=model.POINTER, type_name="int *")
    got = memory.decode(src(_struct.pack("<Q", 0xDEADBEEF)), fld)
    assert got == "0x00000000DEADBEEF"


def test_decode_sans_source_retourne_none():
    assert memory.decode(None, field("a", 0, 4)) is None


# ---------------------------------------------------------------------------
# Buffer de demonstration
# ---------------------------------------------------------------------------

def test_demo_buffer_a_la_taille_de_la_structure():
    assert len(memory.make_demo_buffer(Struct(name="S", size=32))) == 32


def test_demo_buffer_vide_si_taille_inconnue():
    assert memory.make_demo_buffer(Struct(name="S", size=None)) == b""


def test_demo_buffer_est_deterministe():
    s = Struct(name="S", size=64)
    assert memory.make_demo_buffer(s) == memory.make_demo_buffer(s)


def test_membres_const_et_volatile_decodes():
    """'float volatile', 'bool const' : decodes comme le type nu (avant : aucune valeur)."""
    payload = _struct.pack("<f?xH", 2.5, True, 513)
    assert memory.decode(src(payload), field("v", 0, 4, type_name="float volatile")) == "2.5"
    assert memory.decode(src(payload), field("b", 4, 1, type_name="bool const")) == "true"
    assert memory.decode(src(payload), field("n", 6, 2, type_name="::uint16_t volatile")) == "513"


def test_caracteres_larges_et_atomique_decodes():
    """Caracteres larges lus comme leur code (wchar_t non signe sur 2 octets sous Windows,
    signe sur 4 ailleurs) ; std::atomic<T> lu comme sa valeur."""
    payload = _struct.pack("<Hi", 0xFFFF, -2)
    assert memory.decode(src(payload), field("w2", 0, 2, type_name="wchar_t")) == "65535"
    assert memory.decode(src(payload), field("w4", 2, 4, type_name="wchar_t")) == "-2"
    assert memory.decode(src(b"\xe9"), field("c8", 0, 1, type_name="char8_t")) == "233"
    assert memory.decode(src(_struct.pack("<I", 0x1F600)),
                         field("c32", 0, 4, type_name="char32_t")) == str(0x1F600)
    valeur = field("seq", 0, 4, type_name="::uint32_t")
    seq = field("seq", 0, 4, type_name="atomic<unsigned int>", kind=model.CLASS,
                container="atomic", elem=valeur)
    assert memory.decode(src(_struct.pack("<I", 42)), seq) == "42"


# ---------------------------------------------------------------------------
# Tableaux
# ---------------------------------------------------------------------------

def _tableau(length, size, elem_type, elem_kind=model.FUNDAMENTAL, **kw):
    return field("t", 0, size, type_name="?", kind=model.ARRAY, array_len=length,
                 elem_type=elem_type, elem_kind=elem_kind, **kw)


def test_tableau_de_scalaires():
    """Un float[4] n'affichait aucune valeur dans l'IHM."""
    payload = _struct.pack("<4f", 1.5, -2, 0, 1e9)
    assert memory.decode(src(payload), _tableau(4, 16, "float")) == "[1.5, -2, 0, 1e+09]"
    assert memory.decode(src(payload[:8]), _tableau(4, 16, "float")) is None   # hors du buffer


def test_long_tableau_abrege():
    payload = _struct.pack("<10i", *range(10))
    assert memory.decode(src(payload), _tableau(10, 40, "int")) == "[0, 1, 2, 3, 4, 5, 6, 7, ...]"


def test_tableau_a_deux_dimensions():
    payload = _struct.pack("<6h", *range(6))
    fld = _tableau(2, 12, "short int [3]")
    assert memory.decode(src(payload), fld) == "[[0, 1, 2], [3, 4, 5]]"
    ligne = memory.element(fld, 1)
    assert (ligne.abs_offset, ligne.array_len, ligne.elem_type) == (6, 3, "short int")
    cube = memory.element(_tableau(2, 48, "int [3][2]"), 0)
    assert (cube.array_len, cube.elem_type, cube.size) == (3, "int [2]", 24)
    noms = _tableau(2, 8, "char [4]")
    assert memory.decode(src(b"ab\0\0cd\0\0"), noms) == '["ab", "cd"]'


def test_tableau_d_enums_et_de_structures():
    fld = _tableau(2, 2, "M", model.ENUM, enum_items=[("A", 0), ("B", 200)],
                   enum_base="unsigned char")
    assert memory.decode(src(b"\x00\xc8"), fld) == "[A (0), B (200)]"
    assert memory.decode(src(bytes(8)), _tableau(2, 8, "::P", model.STRUCT)) is None
