"""Suite de la revue de decembre 2026 : les points laisses ouverts par la PR 17.

Comme pour test_revue_regressions, un cas qui depend de ce que castxml rend
part d'un vrai header.
"""

import pytest

import toolchain
from scry import model
from scry.codegen import raven
from scry.config import load_config
from scry.parsing.introspect import Introspector

needs_castxml = pytest.mark.skipif(toolchain.CASTXML is None, reason="castxml absent")


def _parse(directory, text):
    (directory / "h.h").write_text(text, encoding="utf-8")
    ini = directory / "scry.ini"
    ini.write_text(toolchain.ini_paths(cache="off") + toolchain.ini_castxml(), encoding="utf-8")
    it = Introspector(load_config(ini))
    structs = it.parse([str(directory / "h.h")])
    return it, structs


def _fields(text):
    """{chemin: ligne field decoupee}"""
    return {line.split(" ")[9]: line.split(" ") for line in text.splitlines()
            if line.startswith("field ")}


# ---------------------------------------------------------------------------
# Point 2 : nature de l'element d'un tableau (elem_kind)
# ---------------------------------------------------------------------------
TABLEAUX = """#pragma once
#include <cstdint>
enum class Mode : int { A, B, C };
enum class E8 : std::uint8_t { X = 200 };
struct S { int a; float b; };
struct Arr {
    Mode m1[3];
    Mode m2[2][2];
    E8 u[2];
    int* p[2];
    int* pp[2][3];
    S s2[2][3];
    double d[2][2];
};
extern Arr g_arr;
extern Mode g_modes[4];
"""


@pytest.fixture(scope="module")
def tableaux(tmp_path_factory):
    if toolchain.CASTXML is None:
        pytest.skip("castxml absent")
    return _parse(tmp_path_factory.mktemp("tableaux"), TABLEAUX)


@needs_castxml
def test_elem_kind_dans_le_modele(tableaux):
    it, _ = tableaux
    arr = next(v for v in it.variables if v.name == "g_arr").field
    kinds = {c.name: c.elem_kind for c in arr.children}
    assert kinds["m1"] == kinds["m2"] == kinds["u"] == model.ENUM
    assert kinds["p"] == kinds["pp"] == model.POINTER
    assert kinds["s2"] == model.STRUCT
    assert kinds["d"] == model.FUNDAMENTAL
    m2 = next(c for c in arr.children if c.name == "m2")
    assert m2.enum_type.endswith("Mode") and [n for n, _ in m2.enum_items] == ["A", "B", "C"]


@needs_castxml
def test_tableau_de_pointeurs_a_sa_taille(tableaux):
    """pygccxml ne donne pas la taille d'un pointeur element de tableau."""
    it, _ = tableaux
    arr = next(v for v in it.variables if v.name == "g_arr").field
    sizes = {c.name: c.size for c in arr.children}
    assert sizes["p"] in (8, 16)
    assert sizes["pp"] == 3 * sizes["p"]


@needs_castxml
def test_tableaux_dans_le_rvndesc(tableaux):
    it, _ = tableaux
    text, *_ = raven.build(raven.select_channels(it.variables, ["g_arr", "g_modes"]))
    f = _fields(text)
    ptr = f["p"][5]
    assert f["m1"][3:8] == ["enum", f["m1"][4], "4", "3", "0"]
    assert f["m2"][3] == "enum" and f["m2"][6] == "4" and f["m2"][7] == "0"
    assert f["u"][3] == "uint" and f["u"][7] == "1"      # enum non signee
    assert f["p"][3] == "pointer" and f["p"][6] == "2" and ptr in ("4", "8")
    assert f["pp"][3] == "pointer" and f["pp"][5] == ptr and f["pp"][6] == "6"
    assert f["s2"][3] == "other" and f["s2"][5] == "48" and f["s2"][6] == "1"
    assert f["d"][3:7] == ["float", f["d"][4], "8", "4"]
    # Variable globale tableau d'enums, canal a elle seule.
    assert f["g_modes"][3] == "enum" and f["g_modes"][6] == "4" and f["g_modes"][7] == "0"


def test_element_count_et_element_size():
    m = model.Field(name="m", type_name="int [3][4]", kind=model.ARRAY, size=48,
                    array_len=3, elem_type="int [4]")
    assert model.element_count(m) == 12 and model.element_size(m) == 4
    scalar = model.Field(name="x", type_name="int", kind=model.FUNDAMENTAL, size=4)
    assert model.element_count(scalar) == 1 and model.element_size(scalar) == 4


def test_tableau_d_enums_non_signees():
    e = model.Field(name="e", type_name="E [2]", kind=model.ARRAY, size=2, array_len=2,
                    elem_type="E", elem_kind=model.ENUM, enum_items=[("X", 200)])
    assert e.enum_unsigned
    assert model.enum_cases(e) == [(200, "X")]


# ---------------------------------------------------------------------------
# Point 7 : [pybind] expose et hide suivent la regle des autres filtres
# ---------------------------------------------------------------------------
def _cfg(tmp_path, pybind):
    ini = tmp_path / "scry.ini"
    ini.write_text("[pybind]\n" + pybind, encoding="utf-8")
    return load_config(str(ini))


def _var(name):
    return model.Variable(name=name.split("::")[-1], qualified_name=name,
                          field=model.Field(name=name, type_name="int",
                                            kind=model.FUNDAMENTAL, size=4))


def test_expose_sans_joker_vaut_pour_le_namespace(tmp_path):
    from scry.codegen import pybind
    variables = [_var("app::g_etat"), _var("app::interne::g_x"), _var("autre::g_y")]
    cfg = _cfg(tmp_path, "expose = app\nhide = app::interne\n")
    assert [v.qualified_name for v in pybind.select_variables(variables, cfg)] \
        == ["app::g_etat"]


def test_expose_par_motif_inchange(tmp_path):
    from scry.codegen import pybind
    variables = [_var("app::g_etat"), _var("autre::g_y")]
    cfg = _cfg(tmp_path, "expose = autre::*\n")
    assert [v.qualified_name for v in pybind.select_variables(variables, cfg)] == ["autre::g_y"]


def test_functions_sans_joker_vaut_pour_le_namespace(tmp_path):
    from scry.codegen import pybind
    def fn(q):
        return model.Function(name=q.split("::")[-1], qualified_name=q,
                              returns=model.TypeRef(cpp="void"))
    fns = [fn("app::f"), fn("app::cache::g"), fn("ext::h")]
    cfg = _cfg(tmp_path, "functions = app ; ext::h\nhide_functions = app::cache\n")
    out = pybind.select_functions(fns, cfg)
    assert [b.fn.qualified_name for b in out] == ["app::f", "ext::h"]
    assert [b.explicit for b in out] == [False, True]


# ---------------------------------------------------------------------------
# Point 8 : alias C++ sans collision, headers de meme nom distingues
# ---------------------------------------------------------------------------
def _struct(name, header=""):
    return model.Struct(name=name, size=4, header=header)


def test_alias_sans_collision(tmp_path):
    from scry.codegen import generator
    cfg = _cfg(tmp_path, "")
    ctx = generator.build_context([_struct("a::b"), _struct("a__b"), _struct("c")], cfg)
    aliases = [s["alias"] for s in ctx["structs"]]
    assert aliases == ["abi_a__b", "abi_a__b_2", "abi_c"]
    assert len({s["func"] for s in ctx["structs"]}) == 3


def test_headers_de_meme_nom_distingues(tmp_path):
    from scry.codegen import generator
    (tmp_path / "inc" / "a").mkdir(parents=True)
    (tmp_path / "inc" / "b").mkdir(parents=True)
    ini = tmp_path / "scry.ini"
    ini.write_text("[castxml]\ninclude_paths = inc\n", encoding="utf-8")
    cfg = load_config(str(ini))
    a, b = str(tmp_path / "inc" / "a" / "types.h"), str(tmp_path / "inc" / "b" / "types.h")
    assert generator.source_headers([_struct("A", a), _struct("B", b)], cfg) \
        == ["a/types.h", "b/types.h"]
    # Hors de tout include dir : nom court, puis chemin absolu en cas de collision.
    x, y = str(tmp_path / "x" / "types.h"), str(tmp_path / "y" / "types.h")
    out = generator.source_headers([_struct("X", x), _struct("Y", y)], cfg)
    assert out[0] == "types.h" and out[1].endswith("/y/types.h") and len(out) == 2
    # Le meme header deux fois : une seule inclusion.
    assert generator.source_headers([_struct("A", a), _struct("A2", a)], cfg) == ["a/types.h"]


# ---------------------------------------------------------------------------
# Point 9 : options de profil avec espaces
# ---------------------------------------------------------------------------
def test_options_cl_avec_espaces_et_antislashs():
    from scry.config import split_flags
    assert split_flags('/O2 /I"C:\\Mes Docs\\inc" /DX=1', msvc=True) \
        == ["/O2", "/IC:\\Mes Docs\\inc", "/DX=1"]
    assert split_flags("", msvc=True) == []


def test_options_gnu_avec_espaces():
    from scry.config import split_flags
    assert split_flags('-O2 -I"/opt/mes docs/inc" -DX=1', msvc=False) \
        == ["-O2", "-I/opt/mes docs/inc", "-DX=1"]


def test_commande_verify_garde_le_chemin_entier(tmp_path):
    from scry import verify
    cfg = _cfg(tmp_path, "")
    cmd = verify.compile_command("cl", cfg, '/I"C:\\Mes Docs"', [], "x.cpp")
    assert "/IC:\\Mes Docs" in cmd
    cmd = verify.gnu_compile_command("g++", cfg, "-I'/a b'", [], "x.cpp")
    assert "-I/a b" in cmd


# ---------------------------------------------------------------------------
# Point 10 : 'char' selon la cible
# ---------------------------------------------------------------------------
def _castxml_cfg(tmp_path, body):
    ini = tmp_path / "scry.ini"
    ini.write_text("[castxml]\n" + body, encoding="utf-8")
    return load_config(str(ini))


@pytest.mark.parametrize("body, attendu", [
    ("", False),
    ("extra_cflags = -Wall -funsigned-char\n", True),
    ("cl_flags = /O2 /J\n", True),
    ("char = unsigned\n", True),
    ("char = signed\nextra_cflags = -funsigned-char\n", False),
    ("extra_cflags = -funsigned-char -fsigned-char\n", False),
])
def test_signe_de_char_selon_la_configuration(tmp_path, body, attendu):
    assert _castxml_cfg(tmp_path, body).char_unsigned is attendu


def _char_var(name, type_name, size, **kw):
    return model.Variable(name=name, qualified_name=name, field=model.Field(
        name=name, type_name=type_name, size=size, **kw))


def test_char_du_rvndesc_suit_la_cible():
    c = _char_var("c", "char", 1, kind=model.FUNDAMENTAL)
    s = _char_var("s", "signed char", 1, kind=model.FUNDAMENTAL)
    t = _char_var("t", "char [4]", 4, kind=model.ARRAY, array_len=4, elem_type="char",
                  elem_kind=model.FUNDAMENTAL)
    signe = _fields(raven.build([c, s, t])[0])
    non_signe = _fields(raven.build([c, s, t], char_unsigned=True)[0])
    assert signe["c"][3] == "int" and non_signe["c"][3] == "uint"
    assert signe["s"][3] == non_signe["s"][3] == "int"       # signed char : toujours signe
    assert signe["t"][3] == "int" and non_signe["t"][3] == "uint"


# ---------------------------------------------------------------------------
# Point 4 : lecteur Python du seqlock garanti sur x86 et x64 seulement
# ---------------------------------------------------------------------------
def test_avertissement_hors_x86(monkeypatch):
    from scry.runtime import shm
    monkeypatch.setattr(shm, "_warned", [])
    assert not shm._warn_weak_order("x86_64") and not shm._warn_weak_order("AMD64")
    with pytest.warns(RuntimeWarning, match="x86 et x64"):
        assert shm._warn_weak_order("aarch64")
    assert not shm._warn_weak_order("armv7l")      # une seule fois par processus
