"""Les static_assert generes attrapent-ils une mauvaise description d'un membre ?

Offset et taille de la structure ne suffisaient pas : 'const char noms[3][4]' decrit sur
3 octets les passait, un float[4] pris pour un int[4] aussi. Ici on abime le modele, un
membre a la fois, et le vrai compilateur doit refuser le header d'assertions.
"""

import copy

import pytest

import toolchain
from scry import model, verify
from scry.codegen import generator
from scry.config import load_config
from scry.parsing.introspect import Introspector

SOURCE = """#pragma once
#include <cstdint>
#include <cstddef>
namespace m {
enum class Mode : std::uint8_t { A, B };
struct P { short a; float b; };
struct Base { std::int64_t herite[2]; };
struct S : Base {
    float gains[4];
    const char noms[3][4] = {};
    volatile unsigned short mot;
    std::uint64_t grand;
    std::size_t taille;
    bool actif;
    long double precis;
    wchar_t large[2];
    Mode modes[2][2];
    P points[2][3];
    P* cible;
    int (*rappel)(int);
    int P::*membre;
    int& lien;
    unsigned bits : 3;
    struct leg { int x; } leg;
    explicit S(int& r) : lien(r) {}
};
}
"""


@pytest.fixture(scope="module")
def modele(tmp_path_factory):
    if toolchain.CASTXML is None or toolchain.KIND is None:
        pytest.skip("castxml ou compilateur absent")
    dossier = tmp_path_factory.mktemp("asserts")
    header = dossier / "m.h"
    header.write_text(SOURCE, encoding="utf-8")
    ini = dossier / "scry.ini"
    ini.write_text(toolchain.ini_paths(dossier / "out") + toolchain.ini_castxml(),
                   encoding="utf-8")
    cfg = load_config(ini)
    return cfg, Introspector(cfg).parse(str(header))


def _erreurs(modele, tmp_path, abime=None):
    """Messages de Scry a la compilation, apres abime(membres de m::S par nom)."""
    cfg, structs = modele
    structs = copy.deepcopy(structs)
    if abime is not None:
        s = next(s for s in structs if s.name == "m::S")
        abime({f.name: f for f in s.fields})
    source = tmp_path / "essai.cpp"
    (tmp_path / "abi.h").write_text(generator.render(structs, cfg, "abi_checks.h.j2"),
                                    encoding="utf-8")
    source.write_text('#include "abi.h"\n', encoding="utf-8")
    run = toolchain.run(toolchain.syntax_only([source], includes=[cfg.output_dir.parent]))
    erreurs = verify.extract_errors(run.stdout + run.stderr)
    assert (run.returncode == 0) == (not erreurs), run.stdout + run.stderr
    assert all(e.startswith("Scry : ") for e in erreurs), erreurs
    return erreurs


def test_le_modele_juste_passe(modele, tmp_path):
    assert _erreurs(modele, tmp_path) == []


def _change(nom, **valeurs):
    def abime(membres):
        for cle, valeur in valeurs.items():
            assert getattr(membres[nom], cle) != valeur
            setattr(membres[nom], cle, valeur)
    return abime


@pytest.mark.parametrize("abime, attendu", [
    # Le bug du 30 decembre 2026 : une dimension perdue.
    (_change("noms", size=3, elem_type="char"), {"sizeof(m::S::noms)", "dimensions de m::S::noms"}),
    (_change("noms", array_len=4, elem_type="char [3]"), {"dimensions de m::S::noms"}),
    (_change("gains", elem_type="int"), {"type de m::S::gains"}),
    (_change("mot", type_name="short int"), {"type de m::S::mot"}),
    (_change("actif", type_name="unsigned char"), {"type de m::S::actif"}),
    (_change("modes", elem_kind=model.POINTER), {"type de m::S::modes"}),
    (_change("cible", kind=model.ENUM), {"type de m::S::cible"}),
    (_change("points", size=40), {"sizeof(m::S::points)"}),
], ids=["dimension-perdue", "dimensions-inversees", "float-int", "signe", "bool", "enum-pointeur",
        "pointeur-enum", "taille-de-structs"])
def test_une_description_fausse_ne_compile_pas(modele, tmp_path, abime, attendu):
    erreurs = _erreurs(modele, tmp_path, abime)
    assert {a for a in attendu if any(a in e for e in erreurs)} == attendu
    assert len(set(erreurs)) == len(attendu), erreurs


def test_membres_couverts(modele):
    cfg, structs = modele
    s = next(s for s in structs if s.name == "m::S")
    faits = {c["member"]: c for c in generator.struct_context(s, cfg)["abi_checks"]}
    assert "bits" not in faits                  # ni offsetof ni sizeof sur un champ de bits
    assert faits["noms"]["dims"] == [3, 4] and faits["noms"]["scalar"] == "char"
    assert faits["herite"]["dims"] == [2]       # membre d'une base publique
    assert faits["leg"]["scalar"] == "" and faits["leg"]["size"] == 4


ADRESSES = """#pragma once
struct P { short a; void f(); };
struct Q { int z; };
struct Multi : P, Q { int k; };
struct Virt : virtual P { int k; };
struct SousVirt : Virt {};
struct Poly { virtual void f(); };
struct Vptr : Q { virtual void g(); };
struct Inconnue;
typedef int P::*Alias;
struct Adresses {
    int P::*simple; int Multi::*multi; int Virt::*virt; int SousVirt::*sous; int Inconnue::*inc;
    Alias alias; int P::*tab[3]; int P::**vers;
    void (P::*f_simple)(); void (Multi::*f_multi)(); void (Virt::*f_virt)();
    void (SousVirt::*f_sous)(); void (Poly::*f_poly)(); void (Vptr::*f_vptr)();
    void (Inconnue::*f_inc)(int); void (P::*f_tab[2])();
    int apres;
    int& ref; const double& ref_const; int&& ref_droite; int (&ref_tab)[4]; int*& ref_ptr;
    int fin;
};
"""


@toolchain.needs_toolchain
def test_pointeurs_sur_membre_et_references(tmp_path):
    """Des headers justes que les assertions refusaient : un pointeur sur membre n'a pas la
    taille d'une adresse, et cl ne donne pas l'offsetof d'une reference."""
    header = tmp_path / "a.h"
    header.write_text(ADRESSES, encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths(tmp_path / "out") + toolchain.ini_castxml(),
                   encoding="utf-8")
    cfg = load_config(ini)
    structs = Introspector(cfg).parse(str(header))
    assert _erreurs((cfg, structs), tmp_path) == []
    s = next(s for s in structs if s.name == "Adresses")
    membres = {f.name: f for f in s.fields}
    # Rien ne se chevauche, et rien n'est lu comme une adresse sans en etre une.
    assert s.padding_bytes() < 40
    assert (membres["simple"].kind, membres["vers"].kind) == (model.UNKNOWN, model.POINTER)
    assert (membres["ref_tab"].kind, membres["ref_tab"].size) == (model.POINTER, 8)
    # Une taille fausse reste refusee.
    membres["f_multi"].size += 8
    assert _erreurs((cfg, structs), tmp_path) == [
        "Scry : sizeof(Adresses::f_multi) differe de castxml (%d)." % membres["f_multi"].size]
