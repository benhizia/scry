"""Cache de parsing (piste E1) : actif par defaut, coupe par « off », vide par
« scry cache --clear », et une deuxieme lecture du meme header ne relance pas castxml.
"""

import os

import toolchain
from scry import cli
from scry.config import DEFAULT_CACHE, load_config
from scry.parsing.introspect import Introspector, cache_files

HEADER = "#pragma once\nnamespace demo { struct Etat { int mode; double vitesse; }; }\n"


def _ini(tmp_path, paths_extra=""):
    ini = tmp_path / "scry.ini"
    castxml = "castxml = %s\n" % toolchain.CASTXML.replace("\\", "/") if toolchain.CASTXML else ""
    ini.write_text("[paths]\nheaders = demo.h\n" + castxml + paths_extra + toolchain.ini_castxml(),
                   encoding="utf-8")
    (tmp_path / "demo.h").write_text(HEADER, encoding="utf-8")
    return ini


def test_actif_par_defaut_a_cote_du_scry_ini(tmp_path, monkeypatch):
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    cfg = load_config(_ini(tmp_path))
    assert cfg.cache_file == tmp_path / DEFAULT_CACHE


def test_off_ou_vide_le_coupe(tmp_path, monkeypatch):
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    for value in ("off", "", "non"):
        assert load_config(_ini(tmp_path, "cache = %s\n" % value)).cache_file is None
    monkeypatch.setenv("SCRY_PATHS_CACHE", "off")
    assert load_config(_ini(tmp_path)).cache_file is None


def test_un_chemin_le_deplace(tmp_path, monkeypatch):
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    cfg = load_config(_ini(tmp_path, "cache = ailleurs/c.dat\n"))
    assert cfg.cache_file == tmp_path / "ailleurs" / "c.dat"


@toolchain.needs_castxml
def test_la_deuxieme_lecture_vient_du_cache(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    ini = _ini(tmp_path)
    cfg = load_config(ini)

    first = Introspector(cfg)
    first.parse()
    assert [t[2] for t in first.report.timings] == ["castxml"]
    files = cache_files(cfg)
    assert len(files) == 1 and os.path.getsize(files[0]) > 0
    assert first.report.cache_path == files[0]

    second = Introspector(load_config(ini))
    structs = second.parse()
    assert [t[2] for t in second.report.timings] == ["cache"]
    assert [s.name for s in structs] == ["demo::Etat"]       # le meme modele, sans castxml
    assert any(line.startswith("[temps] demo.h") and "(cache)" in line
               for line in second.report.lines(verbose=True))

    # scry cache --clear vide, et la lecture suivante repasse par castxml.
    assert cli.main(["cache", "--clear", "-c", str(ini)]) == 0
    assert "Vide : 1 fichier(s)" in capsys.readouterr().out
    assert cache_files(cfg) == []
    third = Introspector(load_config(ini))
    third.parse()
    assert [t[2] for t in third.report.timings] == ["castxml"]


@toolchain.needs_castxml
def test_coupe_rien_n_est_ecrit(tmp_path, monkeypatch):
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    cfg = load_config(_ini(tmp_path, "cache = off\n"))
    it = Introspector(cfg)
    it.parse()
    assert [t[2] for t in it.report.timings] == ["castxml"]
    assert it.report.cache_path is None
    assert not (tmp_path / ".scry_cache").exists()


@toolchain.needs_castxml
def test_le_meme_contenu_a_deux_chemins(tmp_path, monkeypatch):
    """Le cache de pygccxml ne signe que le contenu : la deuxieme copie rendait 0 structure."""
    monkeypatch.delenv("SCRY_PATHS_CACHE", raising=False)
    cfg = load_config(_ini(tmp_path))
    lus = []
    for dossier, type_t in (("a", "char"), ("b", "double")):
        (tmp_path / dossier).mkdir()
        # Meme header, mais son #include relatif ne designe pas le meme fichier.
        (tmp_path / dossier / "t.h").write_text("typedef %s T;\n" % type_t, encoding="utf-8")
        copie = tmp_path / dossier / "q.h"
        copie.write_text('#pragma once\n#include "t.h"\nstruct Q { T t; };\n', encoding="utf-8")
        lus.append(copie)
    for copie, taille in zip(lus, (1, 8)):
        for attendu in ("castxml", "cache"):
            it = Introspector(cfg)
            structs = it.parse([str(copie)])
            assert [(s.name, s.size) for s in structs] == [("Q", taille)]
            assert os.path.samefile(structs[0].header, copie)
            assert it.report.timings[0][2] == attendu
