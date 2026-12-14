"""Non-regression des defauts trouves a la revue de decembre 2026.

Chaque test echouait avant sa correction. Ceux qui demandent castxml partent
d'un vrai header : les defauts venaient justement de ce que castxml rend, que
les modeles fabriques a la main ne reproduisaient pas.
"""

import struct as _struct

import pytest

import toolchain
from scry import model
from scry.codegen import raven
from scry.config import load_config
from scry.model import Field, Struct
from scry.parsing.introspect import Introspector
from scry.runtime import memory, shm
from scry.ui import tree

needs_castxml = pytest.mark.skipif(toolchain.CASTXML is None, reason="castxml absent")

PROBE = """#pragma once
struct Probe {
    char a;
    int b : 4;
    long big;
    unsigned long ubig;
    int m[3][4];
    union { int u1; float u2; };
    union { short v1; char v2; };
};
extern Probe g_probe;
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if toolchain.CASTXML is None:
        pytest.skip("castxml absent")
    d = tmp_path_factory.mktemp("probe")
    (d / "probe.h").write_text(PROBE, encoding="utf-8")
    ini = d / "scry.ini"
    ini.write_text(toolchain.ini_paths(cache="off", headers="probe.h")
                   + toolchain.ini_castxml(), encoding="utf-8")
    it = Introspector(load_config(ini))
    structs = it.parse()
    return structs[0], it.variables


def _member(s, name):
    return next(f for f, _ in s.walk() if f.name == name)


# ---------------------------------------------------------------------------
# long et unsigned long : 8 octets sous LP64, struct '<l' n'en lit que 4
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("type_name, size, fmt, value", [
    ("long int", 8, "<q", -(1 << 40)),
    ("long unsigned int", 8, "<Q", (1 << 63) + 5),
    ("long int", 4, "<i", -7),          # Windows, LLP64
    ("long unsigned int", 4, "<I", 0xFFFFFFF0),
])
def test_long_decode_sur_sa_vraie_taille(type_name, size, fmt, value):
    f = Field(name="x", type_name=type_name, kind=model.FUNDAMENTAL, size=size)
    assert memory.decode(memory.BufferSource(_struct.pack(fmt, value)), f) == str(value)


def test_long_en_fin_de_buffer_lu_sans_deborder():
    # 4 octets lus pour un long de 4 : un format de 8 retournerait None.
    f = Field(name="x", type_name="long int", kind=model.FUNDAMENTAL, abs_offset=4, size=4)
    assert memory.decode(memory.BufferSource(b"\0" * 4 + _struct.pack("<i", 9)), f) == "9"


def test_struct_format():
    assert memory.struct_format("long int", 8) == "q"
    assert memory.struct_format("long int", 4) == "i"
    assert memory.struct_format("int", 4) == "i"
    # Caracteres larges decodes depuis la revue du 14 decembre 2026 (leur code).
    assert memory.struct_format("wchar_t", 4) == "i"
    assert memory.struct_format("wchar_t", 2) == "H"


@needs_castxml
def test_long_lu_depuis_un_vrai_header(probe):
    s, _ = probe
    big = _member(s, "big")
    if big.size != 8:
        pytest.skip("long de %s octets sur cette cible" % big.size)
    buf = bytearray(s.size)
    _struct.pack_into("<q", buf, big.abs_offset, 1 << 40)
    assert memory.decode(memory.BufferSource(bytes(buf)), big) == str(1 << 40)


# ---------------------------------------------------------------------------
# Padding : un champ de bits couvre son unite de stockage, pas [octet, octet + sizeof)
# ---------------------------------------------------------------------------
def test_champ_de_bits_au_milieu_de_son_unite():
    """'char a; int b : 4;' sous gcc : b est dans l'int a l'offset 0, bit 8."""
    s = Struct(name="S", size=8, fields=[
        Field(name="a", type_name="char", kind=model.FUNDAMENTAL, offset=0, size=1),
        Field(name="b", type_name="int", kind=model.FUNDAMENTAL, offset=1, size=4,
              bit_offset=0, bit_width=4),
    ])
    assert s.padding_spans() == [(4, 8)]


def test_unite_de_stockage_packed_au_plus_juste():
    # 6 bits a partir du bit 7 d'un int non aligne (struct packed) : 2 octets.
    assert model.bit_storage_unit(3, 7, 6, 4) == (3, 2, 7)
    assert model.bit_storage_unit(0, 0, 70, 8) is None


@needs_castxml
def test_padding_d_un_vrai_champ_de_bits(probe):
    s, _ = probe
    b = _member(s, "b")
    start, size, _ = model.bit_storage_unit(b.offset, b.bit_offset, b.bit_width, b.size)
    holes = s.padding_spans()
    # Aucun trou dans l'unite de b ; tout ce qui la separe de 'big' est un trou.
    assert not any(h0 < start + size and start < h1 for h0, h1 in holes)
    big = _member(s, "big")
    if start + size < big.offset:
        assert (start + size, big.offset) in holes


# ---------------------------------------------------------------------------
# .rvndesc : tableaux multidimensionnels aplatis
# ---------------------------------------------------------------------------
def _fields_of(text):
    return [line.split() for line in text.splitlines() if line.startswith("field ")]


def test_tableau_2d_aplati_en_elements_scalaires():
    m = Field(name="m", type_name="int [3][4]", kind=model.ARRAY, offset=0, abs_offset=0,
              size=48, access_path="g.m", array_len=3, elem_type="int [4]")
    var = model.Variable(name="g", qualified_name="g", field=Field(
        name="g", type_name="T", kind=model.STRUCT, size=48, children=[m]))
    text, *_ = raven.build([var])
    kind, off, esize, count = _fields_of(text)[0][3:7]
    assert (kind, off, esize, count) == ("int", "0", "4", "12")


@needs_castxml
def test_tableau_2d_d_un_vrai_header(probe):
    _, variables = probe
    text, *_ = raven.build(variables)
    m = next(f for f in _fields_of(text) if f[-1] == "m")
    assert m[3:7] == ["int", str(_member(probe[0], "m").offset), "4", "12"]


# ---------------------------------------------------------------------------
# scry raven --struct : un nom court ambigu est refuse
# ---------------------------------------------------------------------------
def _st(name):
    return Struct(name=name, size=4, fields=[
        Field(name="x", type_name="int", kind=model.FUNDAMENTAL, size=4)])


def test_nom_court_ambigu_refuse():
    with pytest.raises(ValueError, match="ambigu.*a::Etat.*b::Etat"):
        raven.select_types([_st("a::Etat"), _st("b::Etat")], ["Etat"])


def test_nom_qualifie_leve_l_ambiguite():
    out = raven.select_types([_st("a::Etat"), _st("b::Etat")], ["b::Etat"])
    assert out[0].qualified_name == "b::Etat"


def test_nom_complet_prime_sur_un_nom_court():
    out = raven.select_types([_st("Etat"), _st("app::Etat")], ["Etat"])
    assert out[0].qualified_name == "Etat"


def test_nom_court_unique_accepte():
    assert raven.select_types([_st("app::Etat")], ["Etat"])[0].qualified_name == "app::Etat"


# ---------------------------------------------------------------------------
# IHM : deux freres de meme libelle n'ont pas le meme id
# ---------------------------------------------------------------------------
def test_ids_uniques_avec_deux_unions_anonymes():
    def union(off):
        return Field(name="", type_name="<union anonyme>", kind=model.UNION, offset=off,
                     abs_offset=off, size=4, is_anonymous=True, children=[
                         Field(name="u%d" % off, type_name="int", kind=model.FUNDAMENTAL,
                               offset=0, abs_offset=off, size=4)])
    root = tree.build_tree(Struct(name="S", size=8, fields=[union(0), union(4)]))
    ids = [n.id for n, _ in root.walk()]
    assert len(ids) == len(set(ids))
    second = root.children[1]
    assert tree.find(root, second.id) is second


@needs_castxml
def test_ids_uniques_sur_un_vrai_header(probe):
    ids = [n.id for n, _ in tree.build_tree(probe[0]).walk()]
    assert len(ids) == len(set(ids))


# ---------------------------------------------------------------------------
# Fusion multi-headers : meme nom, offset et taille, mais autre type ou autres bits
# ---------------------------------------------------------------------------
def _bits(type_name, width):
    return Struct(name="S", size=4, align=4, fields=[
        Field(name="x", type_name=type_name, kind=model.FUNDAMENTAL, size=4,
              bit_offset=0, bit_width=width)])


def test_layouts_divergents_par_les_bits_ou_le_type():
    same = Introspector._same_layout
    assert same(_bits("int", 3), _bits("int", 3))
    assert not same(_bits("int", 3), _bits("int", 5))
    assert not same(_bits("int", 3), _bits("unsigned int", 3))


# ---------------------------------------------------------------------------
# SHM : un en-tete plus court que le protocole est refuse
# ---------------------------------------------------------------------------
def test_en_tete_trop_court_annonce_refuse():
    head = _struct.pack("<IIIIQQ", shm.MAGIC, shm.VERSION, 16, 4, 2, 0)
    with pytest.raises(shm.ShmError, match="minimum"):
        shm.parse_header(head + b"\0" * (shm.HEADER_SIZE - len(head)))
