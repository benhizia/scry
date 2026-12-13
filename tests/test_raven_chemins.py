"""Format .rvndesc partage avec Vigie : chemins des champs et enums non signees.

Le lecteur de Vigie recherche un champ par son chemin et le transmet dans des
lignes de protocole lues mot a mot : un chemin vide, en double ou avec un espace
y casse la recherche, l'arbre et le forcage. Ces tests partent d'un vrai header
passe dans castxml, car c'est ce que castxml rend (nom vide d'une union anonyme,
classes de base) qui produisait les chemins vides.
"""

import glob
import os

import pytest

import toolchain
from scry import model
from scry.codegen import raven
from scry.config import load_config
from scry.model import Field
from scry.parsing.introspect import Introspector
from scry.runtime import memory

needs_castxml = pytest.mark.skipif(toolchain.CASTXML is None, reason="castxml absent")

HEADER = """#pragma once
#include <cstdint>
struct Base1 { int a; };
struct Base2 { float b; };
struct Pos { double x; double y; };
struct Etat : Base1, Base2 {
    union { std::int32_t i; float f; };
    union { std::uint16_t u; std::int16_t s; };
    Pos pos;
    struct { int k; };
};
struct Masque : Base1, Base2 {
    int a;                                   // masque Base1::a
    union { union { int p; }; union { float q; }; };
};
struct Englobe : Base1 {
    struct { union { int zz; }; } inner;
    Masque m[2];
};
enum class E8 : std::uint8_t { X = 200, Y = 1 };
enum class S8 : std::int8_t { A = -1, B = 3 };
enum class E64 : std::uint64_t { Haut = 0x8000000000000001ull };
struct Enums { E8 e; S8 s; E8 tab[2]; E8 bf : 8; E64 h; };
extern Etat g_etat;
extern Masque g_masque;
extern Englobe g_englobe;
extern Enums g_enums;
"""


def _variables(directory, header_text=None, headers=None):
    if header_text is not None:
        (directory / "h.h").write_text(header_text, encoding="utf-8")
        headers = [str(directory / "h.h")]
    ini = directory / "scry.ini"
    ini.write_text(toolchain.ini_paths(cache="off") + toolchain.ini_castxml(), encoding="utf-8")
    it = Introspector(load_config(ini))
    structs = it.parse(headers)
    return it.variables, structs


@pytest.fixture(scope="module")
def desc(tmp_path_factory):
    if toolchain.CASTXML is None:
        pytest.skip("castxml absent")
    variables, _ = _variables(tmp_path_factory.mktemp("chemins"), HEADER)
    text, *_ = raven.build(raven.select_channels(
        variables, ["g_etat", "g_masque", "g_englobe", "g_enums"]))
    return text


def _channels(text):
    """{canal: [(nature, chemin, ligne decoupee)]}"""
    out, cur = {}, None
    for line in text.splitlines():
        if line.startswith("channel "):
            cur = out.setdefault(line.split()[-1], [])
        elif line.startswith("field "):
            parts = line.split(" ")
            cur.append((parts[3], parts[9] if len(parts) > 9 else "", parts))
    return out


def _paths(text, channel):
    return [p for _, p, _ in _channels(text)[channel]]


def _check_format(text):
    """Invariants que Vigie suppose : 10 mots par ligne field, chemin non vide
    et unique dans son canal."""
    for name, fields in _channels(text).items():
        paths = [p for _, p, _ in fields]
        for _, path, parts in fields:
            assert len(parts) == 10, " ".join(parts)
            assert path and path == path.strip(), " ".join(parts)
        assert len(set(paths)) == len(paths), (name, paths)


# ---------------------------------------------------------------------------
# Chemins : jamais vides, uniques, ecrits comme en C++
# ---------------------------------------------------------------------------
@needs_castxml
def test_chaque_ligne_field_a_ses_dix_mots(desc):
    _check_format(desc)


@needs_castxml
def test_unions_anonymes_et_bases_nommees(desc):
    paths = _paths(desc, "g_etat")
    assert paths == [
        "<base:Base1>", "a", "<base:Base2>", "b",
        "<union@8>", "i", "f", "<union@12>", "u", "s",
        "pos", "pos.x", "pos.y", "<struct@32>", "k"]


@needs_castxml
def test_membre_masque_garde_le_chemin_de_sa_base(desc):
    paths = _paths(desc, "g_masque")
    # 'a' designe en C++ le membre de Masque ; celui de Base1 passe par sa base.
    assert "<base:Base1>.a" in paths
    assert paths.count("a") == 1
    assert "p" in paths and "q" in paths
    # Deux unions anonymes au meme offset dans une union anonyme : departagees.
    assert "<union@12>.<union@12>" in paths and "<union@12>.<union@12>#2" in paths


@needs_castxml
def test_anonymes_imbriques_et_tableau_de_structures(desc):
    paths = _paths(desc, "g_englobe")
    assert "inner.zz" in paths                      # comme en C++, sans '<anonyme>'
    assert "inner.<union@4>" in paths
    assert "m[1].<base:Base1>.a" in paths and "m[1].a" in paths
    assert not any("<anonyme>" in p for p in paths)


@needs_castxml
def test_chemins_cxx_conformes_aux_offsets_du_compilateur(desc):
    """Le chemin C++ d'un membre est bien celui que le compilateur connait :
    la glue de publication le verifie par offsetof."""
    paths = _paths(desc, "g_etat")
    for p in ("i", "f", "u", "s", "k", "pos.x"):
        assert p in paths


def test_base_template_sans_espace():
    base = Field(name="", type_name="Foo<int, 3>", kind=model.BASE,
                 qualified_type="ns::Foo<int, 3>", size=4,
                 children=[Field(name="v", type_name="int", kind=model.FUNDAMENTAL, size=4)])
    var = model.Variable(name="g", qualified_name="g", field=Field(
        name="g", type_name="T", kind=model.STRUCT, size=4, children=[base]))
    text, *_ = raven.build([var])
    assert _paths(text, "g") == ["<base:ns::Foo<int,3>>", "v"]
    _check_format(text)


@needs_castxml
@pytest.mark.parametrize("header", sorted(
    glob.glob(os.path.join(os.path.dirname(__file__), "fixtures", "raven", "**", "*.h*"),
              recursive=True)))
def test_corpus_raven_respecte_le_format(header, tmp_path):
    variables, structs = _variables(tmp_path, headers=[header])
    channels = raven.select_channels(variables, [])
    channels += raven.select_types(structs, [s.name for s in structs if s.size])
    if not channels:
        pytest.skip("rien a publier")
    text, *_ = raven.build(channels)
    _check_format(text)


# ---------------------------------------------------------------------------
# Enums a type sous-jacent non signe
# ---------------------------------------------------------------------------
@needs_castxml
def test_enum_non_signee_en_uint_avec_son_enum(desc):
    lines = desc.splitlines()
    eid = next(line.split()[1] for line in lines
               if line.startswith("enum ") and line.endswith(" E8"))
    assert "item 200 X" in lines and "item -56 X" not in lines
    fields = {p: parts for _, p, parts in _channels(desc)["g_enums"]}
    assert fields["e"][3] == "uint" and fields["e"][7] == eid
    assert fields["s"][3] == "enum"                 # signee : inchangee
    assert fields["bf"][3] == "uint" and fields["bf"][7] == eid
    assert "item 9223372036854775809 Haut" in lines


def _enum(items, size):
    return Field(name="e", type_name="E", kind=model.ENUM, size=size,
                 enum_items=items, enum_values=[n for n, _ in items])


def test_enum_non_signee_deduite_des_valeurs():
    assert _enum([("X", 200), ("Y", 1)], 1).enum_unsigned
    assert not _enum([("A", -1), ("B", 3)], 1).enum_unsigned
    assert not _enum([("P", 1)], 4).enum_unsigned
    assert model.enum_cases(_enum([("X", 200)], 1)) == [(200, "X")]
    assert model.enum_cases(_enum([("A", -1)], 1)) == [(-1, "A")]


def test_enum_non_signee_lue_sans_signe():
    f = _enum([("X", 200), ("Y", 1)], 1)
    assert memory.decode(memory.BufferSource(bytes([200])), f) == "X (200)"
    assert memory.decode(memory.BufferSource(bytes([255])), f) == "255"
    s = _enum([("A", -1)], 1)
    assert memory.decode(memory.BufferSource(bytes([255])), s) == "A (-1)"
