"""Garde-fou de la suite : aucune variable SCRY_* ne doit fuir d'un test a l'autre.

Config.get lit SCRY_<SECTION>_<CLE> avant le scry.ini : une variable posee par un
module de test s'impose a tous les tests suivants. C'est arrive : test_filtrage
posait SCRY_PATHS_CASTXML des sa collecte, et test_msvc_env, qui ecrit son propre
[paths] castxml, echouait sur un poste de dev (castxml trouve par le scry.ini du
depot) mais pas en CI (castxml dans le PATH, la variable n'y etait jamais posee).

Un test qui a besoin d'une variable la pose avec monkeypatch, qui la retire apres.
"""

import os

import pytest

_AU_DEPART = {}


def _scry_env():
    return {k: v for k, v in os.environ.items() if k.upper().startswith("SCRY_")}


def pytest_configure(config):
    _AU_DEPART.update(_scry_env())


def pytest_collection_finish(session):
    if _scry_env() != _AU_DEPART:
        raise pytest.UsageError(
            "la collecte des tests a modifie les variables SCRY_* : %r -> %r "
            "(un module de test touche os.environ a l'import ; passer par monkeypatch)"
            % (_AU_DEPART, _scry_env()))


@pytest.fixture(autouse=True)
def _environnement_scry_intact(request):
    avant = _scry_env()
    yield
    apres = _scry_env()
    assert apres == avant, (
        "%s laisse les variables SCRY_* modifiees : %r -> %r (utiliser monkeypatch)"
        % (request.node.nodeid, avant, apres))
