"""Ligne de commande : aiguillage, options communes, codes de retour.

Les commandes qui parsent un header sont exercees ailleurs, avec castxml.
Ici, ce qui se decide avant ou a cote du parsing : une erreur de
configuration, un profil inconnu, le cache, et le traitement des exceptions,
que la CI lit par le code de retour.
"""

import os

import pytest

from scry import cli, config


@pytest.fixture(autouse=True)
def _isole(monkeypatch, tmp_path):
    for var in list(os.environ):
        if var.startswith("SCRY_"):
            monkeypatch.delenv(var)
    monkeypatch.setattr(config, "_CACHE", None)
    monkeypatch.chdir(tmp_path)


def _ini(tmp_path, text="[castxml]\ncompiler = gcc\n"):
    ini = tmp_path / "scry.ini"
    ini.write_text(text, encoding="utf-8")
    return str(ini)


def test_sans_commande_affiche_l_aide(capsys):
    assert cli.main([]) == 1
    assert "scry check" in capsys.readouterr().out


def test_configuration_absente_message_sans_pile(tmp_path, capsys):
    assert cli.main(["-c", str(tmp_path / "absent.ini"), "cache"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("[configuration]") and "Traceback" not in err


def test_scry_config_errone(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SCRY_CONFIG", str(tmp_path / "absent.ini"))
    assert cli.main(["cache"]) == 1
    assert "SCRY_CONFIG" in capsys.readouterr().err


def test_ini_mal_forme(tmp_path, capsys):
    ini = tmp_path / "scry.ini"
    ini.write_text("pas de section\n", encoding="utf-8")
    assert cli.main(["-c", str(ini), "cache"]) == 1
    assert "[configuration]" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["-c", "{ini}", "cache"],          # option commune avant la sous-commande
    ["cache", "-c", "{ini}"],          # ou apres
])
def test_options_communes_des_deux_cotes(tmp_path, capsys, argv):
    ini = _ini(tmp_path, "[paths]\ncache = off\n")
    assert cli.main([a.format(ini=ini) for a in argv]) == 0
    assert "coupe" in capsys.readouterr().out


def test_cache_liste_puis_vide(tmp_path, capsys):
    ini = _ini(tmp_path, "[paths]\ncache = c/parse.dat\n")
    (tmp_path / "c").mkdir()
    for key in ("aaaa", "bbbb"):
        (tmp_path / "c" / ("parse.%s.dat" % key)).write_bytes(b"x" * 1000)
    (tmp_path / "c" / "autre.txt").write_text("garde")

    assert cli.main(["-c", ini, "cache"]) == 0
    out = capsys.readouterr().out
    assert "parse.aaaa.dat" in out and "parse.bbbb.dat" in out and "autre" not in out

    assert cli.main(["-c", ini, "cache", "--clear"]) == 0
    assert "Vide : 2 fichier(s)" in capsys.readouterr().out
    assert sorted(os.listdir(tmp_path / "c")) == ["autre.txt"]

    assert cli.main(["-c", ini, "cache"]) == 0
    assert "vide" in capsys.readouterr().out


def test_verify_profil_inconnu(tmp_path, capsys):
    assert cli.main(["-c", _ini(tmp_path), "verify", "-p", "nimporte"]) == 1
    assert "aucun profil nomme nimporte" in capsys.readouterr().err


def test_viewer_refuse_hors_msvc(tmp_path, capsys):
    assert cli.main(["-c", _ini(tmp_path), "viewer"]) == 1
    assert "MSVC" in capsys.readouterr().err


def test_exception_resumee_avec_son_type(tmp_path, capsys):
    assert cli.main(["-c", _ini(tmp_path), "dump", "-H", "absent.h"]) == 1
    err = capsys.readouterr().err
    assert "[IntrospectionError] Header introuvable" in err
    assert "--traceback" in err


def test_traceback_sur_demande(tmp_path, capsys):
    assert cli.main(["-c", _ini(tmp_path), "--traceback", "dump", "-H", "absent.h"]) == 1
    assert "Traceback" in capsys.readouterr().err


def test_check_sans_header(tmp_path, capsys, monkeypatch):
    from scry.parsing import msvc_env
    monkeypatch.setattr(msvc_env, "locate_castxml", lambda cfg: ("/bin/castxml", "PATH"))
    assert cli.main(["-c", _ini(tmp_path), "check"]) == 0
    out = capsys.readouterr().out
    assert "Headers : Aucun header" in out
    assert "castxml : /bin/castxml  (PATH)" in out


def test_check_castxml_introuvable(tmp_path, capsys, monkeypatch):
    from scry.parsing import msvc_env

    def absent(cfg):
        raise msvc_env.MsvcNotFound("castxml.exe introuvable")
    monkeypatch.setattr(msvc_env, "locate_castxml", absent)
    assert cli.main(["-c", _ini(tmp_path), "check"]) == 1
    assert "[erreur] castxml.exe introuvable" in capsys.readouterr().out


def test_diff_strict_et_ajout(tmp_path, capsys):
    import json
    ref = {"format": "scry-model", "version": 1, "platform": {}, "structs": [
        {"name": "S", "size": 4, "align": 4, "fields": []}]}
    new = dict(ref, structs=ref["structs"] + [{"name": "T", "size": 1, "fields": []}])
    (tmp_path / "ref.json").write_text(json.dumps(ref))
    (tmp_path / "new.json").write_text(json.dumps(new))
    ini = _ini(tmp_path)
    assert cli.main(["-c", ini, "diff", "ref.json", "new.json"]) == 0
    assert cli.main(["-c", ini, "diff", "ref.json", "new.json", "--strict"]) == 1
    assert cli.main(["-c", ini, "diff", "ref.json", "ref.json", "--strict"]) == 0
    assert "[ajoute]   T" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Header en echec : le code de retour le dit
# ---------------------------------------------------------------------------
def _model(*names):
    return {"format": "scry-model", "version": 1, "platform": {},
            "structs": [{"name": n, "size": 4, "align": 4, "fields": []} for n in names]}


class _IntrospecteurPartiel:
    """Un header lu, un autre en echec : ce que rend parse() dans ce cas."""

    def __init__(self, cfg, **_):
        from scry.parsing.introspect import ParseReport
        self.report = ParseReport()
        self.variables, self.functions = [], []

    def parse(self, headers=None):
        self.report.parsed.append("bon.hpp")
        self.report.failures.append(("casse.hpp", "erreur de syntaxe"))
        return []


@pytest.mark.parametrize("argv", [
    ["dump"], ["gen"], ["json", "m.json"], ["raven", "-o", "out"]])
def test_header_en_echec_code_1(tmp_path, capsys, monkeypatch, argv):
    from scry.codegen import raven
    monkeypatch.setattr(cli, "Introspector", _IntrospecteurPartiel)
    monkeypatch.setattr(raven, "generate", lambda *a, **k: [])
    assert cli.main(["-c", _ini(tmp_path)] + argv) == 1
    assert "[echec] casse.hpp" in capsys.readouterr().err


def test_diff_header_en_echec_ne_dit_pas_identiques(tmp_path, capsys, monkeypatch):
    import json
    monkeypatch.setattr(cli, "Introspector", _IntrospecteurPartiel)
    (tmp_path / "ref.json").write_text(json.dumps(_model()), encoding="utf-8")
    assert cli.main(["-c", _ini(tmp_path), "diff", "ref.json"]) == 1
    captured = capsys.readouterr()
    assert "Layouts identiques" not in captured.out
    assert "Comparaison incomplete" in captured.out
    assert "[echec] casse.hpp" in captured.err


# ---------------------------------------------------------------------------
# scry json : l'argument est la sortie, jamais un header a ecraser
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", [
    "mon_header.hpp", "vieux.H", "absent.h", "source.cpp", "notes.txt"])
def test_json_refuse_d_ecraser_un_header(tmp_path, capsys, monkeypatch, name):
    monkeypatch.setattr(cli, "Introspector", _IntrospecteurPartiel)
    cible = tmp_path / name
    if name != "absent.h":
        cible.write_text("struct A { int x; };\n", encoding="utf-8")
    assert cli.main(["-c", _ini(tmp_path), "json", name]) == 1
    err = capsys.readouterr().err
    assert "[erreur]" in err and "-H %s" % name in err
    if name == "absent.h":
        assert not cible.exists()
    else:
        assert cible.read_text(encoding="utf-8") == "struct A { int x; };\n"


@pytest.mark.parametrize("ancien", [None, "", "{\"structs\": []}", "[]", "\ufeff  {}"])
def test_json_remplace_un_export_precedent(tmp_path, monkeypatch, ancien):
    import json
    monkeypatch.setattr(cli, "Introspector", _IntrospecteurPartiel)
    if ancien is not None:
        (tmp_path / "m.json").write_text(ancien, encoding="utf-8")
    cli.main(["-c", _ini(tmp_path), "json", "m.json"])
    assert json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))["structs"] == []


def test_ui_sous_un_python_trop_ancien(monkeypatch, capsys):
    """imgui-bundle demande 3.11 : un message, pas une ImportError."""
    monkeypatch.setattr(cli.sys, "version_info", (3, 9, 13))
    assert cli.main(["ui"]) == 1
    err = capsys.readouterr().err
    assert "Python 3.11" in err and "3.9" in err
