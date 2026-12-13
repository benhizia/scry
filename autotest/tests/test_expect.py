"""Verifications expect/check hors scenario : chaque comparateur, et le message.

Le message est tout ce qu'un rapport d'autotest donne pour comprendre un
echec : il doit dire la valeur obtenue et l'attendu.
"""

import enum

import pytest

from autotest import check, expect
from autotest.expect import ExpectationError, _fmt
from autotest.snapshot import diff, snapshot


@pytest.mark.parametrize("value, method, args", [
    (3, "eq", (3,)), (3, "ne", (4,)), (3, "lt", (4,)), (3, "le", (3,)),
    (3, "gt", (2,)), (3, "ge", (3,)), (3, "between", (1, 3)),
    (1.0, "near", (1.0 + 1e-12,)), (100, "near", (104,), ), (True, "true", ()),
    (0, "false", ()), ("b", "one_of", ("a", "b")),
])
def test_comparateurs_qui_passent(value, method, args):
    kwargs = {"tol": 5} if (method, value) == ("near", 100) else {}
    e = expect(value)
    assert getattr(e, method)(*args, **kwargs) is e     # chainable


@pytest.mark.parametrize("value, method, args, attendu", [
    (3, "eq", (4,), "altitude = 3, attendu 4"),
    (3, "ne", (3,), "attendu different de 3"),
    (3, "lt", (3,), "attendu < 3"),
    (3, "le", (2,), "attendu <= 2"),
    (3, "gt", (3,), "attendu > 3"),
    (3, "ge", (4,), "attendu >= 4"),
    (5, "between", (1, 3), "attendu dans [1, 3]"),
    (0, "true", (), "attendu vrai"),
    (1, "false", (), "attendu faux"),
    ("c", "one_of", ("a", "b"), "attendu parmi 'a', 'b'"),
])
def test_message_dit_obtenu_et_attendu(value, method, args, attendu):
    with pytest.raises(ExpectationError) as err:
        getattr(expect(value, "altitude"), method)(*args)
    assert attendu in str(err.value)


def test_near_tolerance_absolue_ou_relative():
    expect(110.0).near(100, rel=0.1)
    with pytest.raises(ExpectationError, match=r"100 \+/- 5"):
        expect(110.0).near(100, tol=5)
    # La plus large des deux tolerances l'emporte.
    expect(110.0).near(100, tol=1, rel=0.1)
    # tol=0 explicite : egalite exacte, pas le 1e-9 par defaut.
    with pytest.raises(ExpectationError):
        expect(1.0 + 1e-12).near(1.0, tol=0)


def test_near_nan_echoue():
    with pytest.raises(ExpectationError):
        expect(float("nan")).near(0.0, tol=1e9)


def test_satisfies():
    expect(4).satisfies(lambda v: v % 2 == 0, "pair")
    with pytest.raises(ExpectationError, match="satisfaisant pair"):
        expect(3).satisfies(lambda v: v % 2 == 0, "pair")


def test_check_hors_scenario_leve():
    # Sans runner actif, une verification non bloquante ne peut etre notee nulle part.
    with pytest.raises(ExpectationError):
        check(1, "x").eq(2)


def test_libelle_par_defaut():
    with pytest.raises(ExpectationError, match="^valeur = 1, attendu 2$"):
        expect(1).eq(2)


def test_format_des_valeurs():
    class Mode(enum.Enum):
        Vol = 1
    assert _fmt(Mode.Vol) == "Vol"
    assert _fmt(1 / 3) == "0.333333"
    assert _fmt("x") == "'x'"


def test_snapshot_fige_les_listes_et_les_vues():
    class Vue(object):
        def tolist(self):
            return [1, 2]
    source = {"a": [1, {"b": 2}]}
    copie = snapshot(source)
    source["a"][1]["b"] = 3
    assert copie == {"a": [1, {"b": 2}]}
    assert snapshot((Vue(), 3)) == [[1, 2], 3]


def test_diff_cles_longueurs_et_tolerance():
    assert diff({"a": 1}, {"b": 1}) == ["a : supprime", "b : ajoute"]
    assert diff([1, 2], [1]) == ["valeur : 2 elements -> 1"]
    assert diff({"v": [1.0, 2.0]}, {"v": [1.05, 2.0]}, tol=0.1) == []
    assert diff({"v": [1.0, 2.0]}, {"v": [1.5, 2.0]}, tol=0.1) == ["v[0] : 1.0 -> 1.5"]
    assert diff(1, 2) == ["valeur : 1 -> 2"]
