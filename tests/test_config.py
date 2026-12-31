"""Chargement de scry.ini : recherche du fichier, surcharges, conversions.

Tout le reste du projet passe par Config : une erreur ici se propage partout,
et souvent en silence (une option lue fausse garde sa valeur par defaut).
"""

import os

import pytest

from scry import config
from scry.config import load_config


@pytest.fixture(autouse=True)
def _isole(monkeypatch, tmp_path):
    """Ni SCRY_* du poste, ni scry.ini du depot ou de l'utilisateur."""
    for var in list(os.environ):
        if var.startswith("SCRY_"):
            monkeypatch.delenv(var)
    monkeypatch.setattr(config, "_package_dir", lambda: tmp_path / "paquet")
    monkeypatch.setattr(config, "_user_config", lambda: tmp_path / "utilisateur" / "scry.ini")
    monkeypatch.setattr(config, "_CACHE", None)


def _ini(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# -- localisation ---------------------------------------------------------------
def test_trouve_en_remontant_depuis_le_dossier_courant(tmp_path, monkeypatch):
    ini = _ini(tmp_path / "projet" / "scry.ini", "[castxml]\nstd = c++20\n")
    sous = tmp_path / "projet" / "a" / "b"
    sous.mkdir(parents=True)
    monkeypatch.chdir(sous)
    assert config.find_config() == ini.resolve()
    cfg = load_config()
    assert cfg.found and cfg.std == "c++20" and cfg.root == ini.resolve().parent


def test_scry_config_prime_et_doit_exister(tmp_path, monkeypatch):
    _ini(tmp_path / "scry.ini", "")
    autre = _ini(tmp_path / "ailleurs" / "x.ini", "")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCRY_CONFIG", str(autre))
    assert config.find_config() == autre.resolve()
    monkeypatch.setenv("SCRY_CONFIG", str(tmp_path / "absent.ini"))
    with pytest.raises(FileNotFoundError, match="SCRY_CONFIG"):
        config.find_config()


def test_configuration_utilisateur_en_dernier(tmp_path, monkeypatch):
    vide = tmp_path / "vide"
    vide.mkdir()
    monkeypatch.chdir(vide)
    assert config.find_config() is None
    user = _ini(tmp_path / "utilisateur" / "scry.ini", "")
    assert config.find_config() == user


def test_sans_fichier_racine_au_dossier_courant(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config()
    assert not cfg.found and cfg.root == tmp_path
    assert "AUCUN scry.ini" in cfg.describe()


def test_chemin_explicite_absent(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "absent.ini")


def test_memorise_sauf_chemin_explicite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    premier = load_config()
    assert load_config() is premier
    assert load_config(force_reload=True) is not premier
    ini = _ini(tmp_path / "x.ini", "")
    assert load_config(ini) is not load_config(ini)


# -- conversions ----------------------------------------------------------------
def _cfg(tmp_path, text):
    return load_config(_ini(tmp_path / "scry.ini", text))


@pytest.mark.parametrize("valeur, attendu", [
    ("true", True), ("Yes", True), ("on", True), ("1", True), ("oui", True),
    ("false", False), ("no", False), ("OFF", False), ("0", False), ("non", False),
])
def test_booleens(tmp_path, valeur, attendu):
    cfg = _cfg(tmp_path, "[s]\nk = %s\n" % valeur)
    assert cfg.get_bool("s", "k", not attendu) is attendu


def test_booleen_illisible_garde_le_defaut(tmp_path):
    cfg = _cfg(tmp_path, "[s]\nk = ture\nvide =\n")
    assert cfg.get_bool("s", "k", True) is True
    assert cfg.get_bool("s", "k", False) is False
    assert cfg.get_bool("s", "vide", True) is True
    assert cfg.emit_abi_checks is True


def test_entier_illisible_garde_le_defaut(tmp_path):
    cfg = _cfg(tmp_path, "[introspection]\nmax_depth = huit\n")
    assert cfg.max_depth == 8


def test_pourcent_dans_une_valeur(tmp_path):
    """Pas d'interpolation : %LOCALAPPDATA% est un chemin, pas une reference."""
    cfg = _cfg(tmp_path, "[paths]\ncastxml = %LOCALAPPDATA%/castxml/bin\n"
                         "[castxml]\ncl_flags = /DPCT=100%\n")
    assert str(cfg.castxml_path).endswith("%LOCALAPPDATA%/castxml/bin".replace("/", os.sep))
    assert cfg.cl_flags == "/DPCT=100%"


def test_listes_et_chemins(tmp_path):
    absolu = (tmp_path / "abs").resolve()
    cfg = _cfg(tmp_path, "[castxml]\ndefines = A=1 ; B ;; \ninclude_paths = inc; %s\n" % absolu)
    assert cfg.defines == ["A=1", "B"]
    assert cfg.include_paths == [str(tmp_path / "inc"), str(absolu)]
    assert cfg.output_dir == tmp_path / "generated"
    assert cfg.header is None


def test_variable_d_environnement_surcharge(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, "[castxml]\ntoolset = 14.38\n")
    assert cfg.toolset == "14.38"
    monkeypatch.setenv("SCRY_CASTXML_TOOLSET", "14.40")
    assert cfg.toolset == "14.40"
    monkeypatch.setenv("SCRY_INTROSPECTION_INCLUDE_STATIC", "oui")
    assert cfg.include_static is True


def test_valeurs_par_defaut(tmp_path):
    cfg = _cfg(tmp_path, "")
    assert (cfg.compiler, cfg.host, cfg.arch, cfg.std) == ("msvc", "Hostx64", "x64", "c++17")
    assert cfg.cpp_namespace == "scry"
    assert cfg.output_header == "introspection.generated.h"
    assert cfg.abi_header == "abi_checks.generated.h"
    assert cfg.read_header == "read.generated.h"
    assert not cfg.follow_pointers and not cfg.include_non_public
    assert cfg.cache_file == tmp_path / config.DEFAULT_CACHE


def test_compilateur_insensible_a_la_casse(tmp_path):
    assert _cfg(tmp_path, "[castxml]\ncompiler = GCC\n").compiler == "gcc"


def test_scry_ini_avec_bom(tmp_path):
    """Bloc-notes et Visual Studio enregistrent souvent en UTF-8 avec BOM : le BOM
    collait a '[paths]' et la lecture echouait (« File contains no section headers »)."""
    ini = tmp_path / "scry.ini"
    ini.write_text("[codegen]\nnamespace = avec_bom\n", encoding="utf-8-sig")
    assert ini.read_bytes()[:3] == b"\xef\xbb\xbf"
    assert load_config(ini).cpp_namespace == "avec_bom"
