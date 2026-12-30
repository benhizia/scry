"""scry audit : chaque header d'un projet dans le bon etat, avec sa raison."""

import pytest

import toolchain
from scry import audit, cli
from scry.config import load_config


def _projet(tmp_path):
    fichiers = {
        "inc/outils/base.h": "#pragma once\nstruct Base { int a; };\n",
        "src/bon.h": "#pragma once\nstruct Bon { int a; float b[4]; };\n",
        "src/avec_include.h": '#pragma once\n#include "outils/base.h"\n'
                              "struct Fils : Base { double d; };\n",
        "src/introuvable.h": '#pragma once\n#include "nulle/part.h"\nstruct X { int a; };\n',
        "src/double_a/jumeau.h": "#pragma once\n",
        "src/double_b/jumeau.h": "#pragma once\n",
        "src/ambigu.h": '#pragma once\n#include "jumeau.h"\nstruct Y { int a; };\n',
        "src/vingt.h": "#pragma once\ntemplate <typename T> concept Petit = sizeof(T) < 8;\n"
                       "struct V { int a; };\n",
        # Le modele et le compilateur ne voient pas le meme header : castxml definit __castxml__.
        "src/divergent.h": "#pragma once\nstruct D {\n#ifdef __castxml__\n  int a;\n#else\n"
                           "  double a;\n#endif\n};\n",
        "src/interdit.h": "#pragma once\n#ifndef __castxml__\n#error interdit\n#endif\n"
                          "struct I { int a; };\n",
        "third_party/tiers.h": "ceci n'est pas du C++\n",
        ".cache/copie.h": "ceci non plus\n",
    }
    for nom, texte in fichiers.items():
        chemin = tmp_path / "projet" / nom
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(texte, encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths() + toolchain.ini_castxml(), encoding="utf-8")
    return tmp_path / "projet", ini


def test_dossiers_ignores_et_motifs(tmp_path):
    projet, _ = _projet(tmp_path)
    noms = [h.name for h in audit.find_headers([str(projet)], skip=["src/double_*"])]
    assert "base.h" in noms and "tiers.h" not in noms and "copie.h" not in noms
    assert "jumeau.h" not in noms
    # Un header nomme directement passe toujours, et n'est pris qu'une fois.
    bon = str(projet / "src" / "bon.h")
    assert len(audit.find_headers([bon, bon])) == 1


def test_dossier_d_include_seulement_s_il_est_unique(tmp_path):
    projet, _ = _projet(tmp_path)
    connus = audit.find_headers([str(projet)])
    assert audit.include_dir("outils/base.h", connus) == str((projet / "inc").resolve())
    assert audit.include_dir("jumeau.h", connus) is None
    assert audit.include_dir("nulle/part.h", connus) is None


@pytest.fixture(scope="module")
def etats(tmp_path_factory):
    if toolchain.CASTXML is None or toolchain.KIND is None:
        pytest.skip("castxml ou compilateur absent")
    projet, ini = _projet(tmp_path_factory.mktemp("audit"))
    resultats = audit.run(audit.find_headers([str(projet)]), load_config(ini))
    return projet, {r.header.name: r for r in resultats}, resultats


@pytest.mark.parametrize("header, etat, raison", [
    ("bon.h", audit.CONFIRME, ""),
    ("avec_include.h", audit.CONFIRME, ""),
    ("jumeau.h", audit.SANS_STRUCTURE, ""),
    ("introuvable.h", audit.PAS_LU, "include introuvable : nulle/part.h"),
    ("ambigu.h", audit.PAS_LU, "include introuvable : jumeau.h"),
    ("vingt.h", audit.PAS_LU, "demande C++20"),
    ("divergent.h", audit.REFUSE, "Scry : sizeof(D)"),
    ("interdit.h", audit.NON_COMPILABLE, "interdit"),
])
def test_etat_et_raison(etats, header, etat, raison):
    r = etats[1][header]
    assert (r.state, raison in r.reason) == (etat, True), r.reason


def test_compte_rendu(etats):
    projet, par_nom, resultats = etats
    assert par_nom["avec_include.h"].includes == [str((projet / "inc").resolve())]
    assert par_nom["bon.h"].asserts >= 7
    texte = "\n".join(audit.report(resultats))
    assert "2  pas lu" not in texte and "3  pas lu" in texte
    assert "divergent.h : Scry : sizeof(D)" in texte
    assert "bon.h" not in texte                       # les confirmes : avec -v seulement
    assert "bon.h" in "\n".join(audit.report(resultats, verbose=True))
    assert str((projet / "inc").resolve()) in texte


@toolchain.needs_toolchain
def test_ligne_de_commande(tmp_path, capsys):
    projet, ini = _projet(tmp_path)
    bon, vingt = str(projet / "src" / "bon.h"), str(projet / "src" / "vingt.h")
    assert cli.main(["-c", str(ini), "audit", bon]) == 0
    assert "1  confirme" in capsys.readouterr().out
    assert cli.main(["-c", str(ini), "audit", bon, vingt]) == 1
    assert cli.main(["-c", str(ini), "audit", str(tmp_path / "absent")]) == 1


def test_une_erreur_de_la_stl_n_accuse_pas_le_header():
    sortie = ("C:/VS/VC/Tools/MSVC/14.51.36231/include\\type_traits:2025:103: error: "
              "'_Ty1' does not refer to a value\n")
    assert "STL de Visual Studio" in audit._why(sortie)
    assert audit._why("C:/projet/a.h:3:1: error: unknown type name 'X'\n") \
        == "a.h:3 : unknown type name 'X'"
