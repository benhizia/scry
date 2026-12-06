"""Localisation de castxml et origine affichee par 'scry check'."""

import os
from pathlib import Path

import pytest
from pygccxml import utils

from scry.config import load_config
from scry.parsing import msvc_env

EXAMPLE_INI = Path(__file__).resolve().parent.parent / "scry.ini.example"


@pytest.fixture(autouse=True)
def _sans_surcharge(monkeypatch):
    # Une variable positionnee sur le poste fausserait l'origine attendue.
    monkeypatch.delenv(msvc_env.ENV_CASTXML, raising=False)


def _ini(tmp_path, castxml):
    ini = tmp_path / "scry.ini"
    ini.write_text("[paths]\ncastxml = %s\n" % castxml, encoding="utf-8")
    return load_config(ini)


def test_cle_vide_castxml_trouve_dans_le_path(monkeypatch):
    monkeypatch.setattr(utils, "find_xml_generator",
                        lambda *a, **k: ("C:/outils/castxml.exe", "castxml"))
    path, origin = msvc_env.locate_castxml(load_config(EXAMPLE_INI))
    assert path == Path("C:/outils/castxml.exe")
    assert "PATH" in origin


def test_cle_renseignee_prise_depuis_le_ini(tmp_path):
    exe = tmp_path / "castxml.exe"
    exe.write_bytes(b"")
    path, origin = msvc_env.locate_castxml(_ini(tmp_path, exe))
    assert path == exe
    assert "scry.ini" in origin


def test_variable_d_environnement_prioritaire(tmp_path, monkeypatch):
    exe = tmp_path / "castxml.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv(msvc_env.ENV_CASTXML, str(exe))
    path, origin = msvc_env.locate_castxml(load_config(EXAMPLE_INI))
    assert path == exe
    assert msvc_env.ENV_CASTXML in origin


def test_cle_renseignee_fichier_absent(tmp_path):
    with pytest.raises(msvc_env.MsvcNotFound, match="scry.ini"):
        msvc_env.locate_castxml(_ini(tmp_path, tmp_path / "absent.exe"))


def test_introuvable_nulle_part(monkeypatch):
    monkeypatch.setattr(utils, "find_xml_generator", lambda *a, **k: (None, None))
    with pytest.raises(msvc_env.MsvcNotFound, match="PATH"):
        msvc_env.locate_castxml(load_config(EXAMPLE_INI))


def test_vcvars_charge_une_seule_fois(tmp_path, monkeypatch):
    """Chaque appel de vcvars empile PATH, INCLUDE et LIB : au bout de
    quelques appels dans le meme processus, plus aucun sous-processus ne
    demarre. Le second appel doit donc etre servi de memoire."""
    script = tmp_path / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    appels = []

    def faux_set(cmd, **kwargs):
        appels.append(cmd)
        return "INCLUDE=a;b" + chr(10) + "LIB=c;d" + chr(10)

    monkeypatch.setattr(msvc_env.subprocess, "check_output", faux_set)
    monkeypatch.setattr(msvc_env, "_VCVARS_APPLIED", {})
    # apply_vcvars ecrit dans os.environ : sans ceci, le faux INCLUDE restait apres le
    # test, et un vcvars reel deja memorise ne le corrigeait plus ('array' introuvable).
    for var in ("INCLUDE", "LIB"):
        monkeypatch.setenv(var, os.environ.get(var, ""))
    premier = msvc_env.apply_vcvars(tmp_path)
    second = msvc_env.apply_vcvars(tmp_path)
    assert len(appels) == 1
    assert premier == second and premier["INCLUDE"] == "a;b"
