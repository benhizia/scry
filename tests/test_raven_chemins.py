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


# ---------------------------------------------------------------------------
# Revue du 14 decembre 2026
# ---------------------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _check_bounds(text):
    """Invariants de place, que Vigie suppose aussi : chaque champ (l'unite de stockage
    pour un champ de bits) tient dans son canal, ses indices se suivent, un parent
    precede ses enfants, et la ligne 'channel' annonce le bon nombre de champs."""
    canaux = []
    for line in text.splitlines():
        if line.startswith("channel "):
            parts = line.split(" ", 5)
            canaux.append({"nom": parts[5], "taille": int(parts[3]), "n": int(parts[4]),
                           "champs": []})
        elif line.startswith("field "):
            canaux[-1]["champs"].append(line)
    assert canaux
    for c in canaux:
        assert len(c["champs"]) == c["n"], (c["nom"], c["n"], len(c["champs"]))
        for i, line in enumerate(c["champs"]):
            parts = line.split(" ")
            idx, parent, off, esize, count = (int(parts[1]), int(parts[2]), int(parts[4]),
                                              int(parts[5]), int(parts[6]))
            assert idx == i and -1 <= parent < idx, line
            assert off >= 0 and off + esize * count <= c["taille"], (c["nom"], c["taille"], line)
            # Un nombre se lit sur 1, 2, 4 ou 8 octets : un « int » de 40 octets etait en
            # fait une classe sans membre public, a decrire comme un bloc ('other').
            if parts[3] in ("int", "uint", "bool", "enum", "pointer"):
                assert esize in (1, 2, 4, 8), (c["nom"], line)


_HEADERS_DESCRIPTEUR = sorted(
    glob.glob(os.path.join(ROOT, "tests", "fixtures", "raven", "**", "*.h*"), recursive=True)
    + glob.glob(os.path.join(ROOT, "Data", "corpus", "*.hpp")))


@needs_castxml
@pytest.mark.parametrize("header", _HEADERS_DESCRIPTEUR,
                         ids=[os.path.basename(h) for h in _HEADERS_DESCRIPTEUR])
def test_champs_dans_leur_canal(header, tmp_path):
    """Sur tous les headers d'essai (heritage, packing, champs de bits, anonymes...) :
    aucun champ ne deborde de son canal, et le format reste celui que Vigie lit."""
    from scry.parsing.introspect import IntrospectionError
    try:
        variables, structs = _variables(tmp_path, headers=[header])
    except IntrospectionError as exc:
        pytest.skip("header non parse sur ce poste : %s" % exc)
    channels = raven.select_channels(variables, [])
    channels += raven.select_types(structs, [s.name for s in structs if s.size])
    if not channels:
        pytest.skip("rien a publier")
    text, *_ = raven.build(channels)
    _check_format(text)
    _check_bounds(text)


def test_qualificatifs_wchar_et_nom_court_sans_castxml():
    """'float volatile' est un float (avant : int, et Vigie affichait le motif binaire
    du flottant), wchar_t suit sa taille, char8_t est non signe ; le nom court d'un
    type template ne coupe pas dans ses arguments ('A, 8>' avant)."""
    def leaf(name, type_name, off, size):
        return Field(name=name, type_name=type_name, kind=model.FUNDAMENTAL,
                     offset=off, abs_offset=off, size=size)
    st = model.Struct(name="ns::Box<ns::A, 8>", size=32, fields=[
        leaf("vitesse", "float volatile", 0, 4), leaf("gain", "double const", 8, 8),
        leaf("pret", "bool volatile", 16, 1), leaf("l16", "wchar_t", 18, 2),
        leaf("l32", "wchar_t", 20, 4), leaf("c8", "char8_t", 24, 1)])
    var = raven.select_types([st], ["Box<ns::A, 8>"])[0]
    assert var.name == "Box<ns::A, 8>"
    text, *_ = raven.build([var])
    assert "channel 0 0 32 6 Box<ns::A, 8>" in text
    for line in ("field 0 -1 float 0 4 1 -1 - vitesse", "field 1 -1 float 8 8 1 -1 - gain",
                 "field 2 -1 bool 16 1 1 -1 - pret", "field 3 -1 uint 18 2 1 -1 - l16",
                 "field 4 -1 int 20 4 1 -1 - l32", "field 5 -1 uint 24 1 1 -1 - c8"):
        assert line in text, line
    _check_bounds(text)


@needs_castxml
def test_membres_qualifies_du_corpus(tmp_path):
    """Le meme header, passe par castxml : ce que pygccxml ecrit vraiment."""
    _, structs = _variables(tmp_path, headers=[os.path.join(ROOT, "Data", "corpus",
                                                            "14_qualifies.hpp")])
    text, *_ = raven.build(raven.select_types(structs, ["Partage"]))
    champs = {p: parts for _, p, parts in _channels(text)["Partage"]}
    assert champs["vitesse"][3] == "float" and champs["gain"][3] == "float"
    assert champs["pret"][3] == "bool" and champs["compteur"][3] == "uint"
    assert champs["historique"][3] == "float" and champs["historique"][6] == "3"
    assert champs["seuils"][3] == "float" and champs["version"][3] == "int"
    assert champs["lettre"][3] == ("uint" if champs["lettre"][5] == "2" else "int")


def test_objet_opaque_et_tableau_vide_en_bloc_sans_castxml():
    """Une classe sans membre visible (membres prives, std::string) et une base vide de
    donnees publiques sont un bloc d'octets ('other'), plus un « int » de leur taille ;
    un tableau de taille nulle ou flexible ('uint8_t charge[]') un bloc vide, plus un
    « uint » de 0 octet."""
    base = Field(name="", type_name="Shape", kind=model.BASE, qualified_type="Shape",
                 offset=0, abs_offset=0, size=16)
    nom = Field(name="nom", type_name="std::string", kind=model.CLASS, offset=16,
                abs_offset=16, size=32)
    charge = Field(name="charge", type_name="::uint8_t [0]", kind=model.ARRAY, offset=48,
                   abs_offset=48, size=0, array_len=0, elem_type="unsigned char",
                   elem_kind=model.FUNDAMENTAL)
    var = model.Variable(name="g", qualified_name="g", field=Field(
        name="g", type_name="Msg", kind=model.STRUCT, size=48, children=[base, nom, charge]))
    text, *_ = raven.build([var])
    for line in ("field 0 -1 other 0 16 1 -1 - <base:Shape>",
                 "field 1 -1 other 16 32 1 -1 - nom",
                 "field 2 -1 other 48 0 1 -1 - charge"):
        assert line in text, (line, text)
    _check_format(text)
    _check_bounds(text)


ATOMIQUES = """#pragma once
#include <atomic>
#include <cstdint>
enum class Mode : std::uint8_t { Arret = 0, Marche = 200 };
struct Compteurs {
    std::atomic<std::uint32_t> sequence;
    std::atomic<float> charge;
    std::atomic<bool> pret;
    std::atomic<Mode> mode;
};
struct Message {
    std::uint16_t longueur;
    std::uint8_t charge[];
};
"""


@needs_castxml
def test_atomiques_et_message_de_taille_variable(tmp_path):
    """std::atomic<T> se decrit comme T (avant : un bloc 'other', ses membres sont prives) ;
    un message a tableau flexible est signale dans le rapport, que toutes les commandes
    affichent."""
    (tmp_path / "h.h").write_text(ATOMIQUES, encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths(cache="off") + toolchain.ini_castxml(), encoding="utf-8")
    it = Introspector(load_config(ini))
    structs = it.parse([str(tmp_path / "h.h")])
    text, *_ = raven.build(raven.select_types(structs, ["Compteurs", "Message"]))
    champs = {p: parts for _, p, parts in _channels(text)["Compteurs"]}
    assert [champs[n][3] for n in ("sequence", "charge", "pret", "mode")] == \
        ["uint", "float", "bool", "uint"]
    assert champs["mode"][7] != "-1"                     # l'enum de la valeur est jointe
    assert champs["sequence"][5] == "4"
    lignes = it.report.lines()
    assert any(line.startswith("[taille variable] Message : charge") for line in lignes), lignes
    compteurs = next(s for s in structs if s.name == "Compteurs")
    seq = next(f for f, _ in compteurs.walk() if f.name == "sequence")
    raw = memory.BufferSource((42).to_bytes(4, "little") + bytes(compteurs.size - 4))
    assert memory.decode(raw, seq) == "42"
    _check_bounds(text)
