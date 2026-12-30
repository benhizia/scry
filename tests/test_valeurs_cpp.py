"""Valeurs affichees par le visualiseur C++, relues et comparees.

Le header genere est compile contre un faux ImGui qui ecrit chaque ligne au lieu de la
dessiner. Deux comparaisons : avec les valeurs que le compilateur a mises dans une instance,
et avec l'IHM Python, sur les memes octets, pour tout le corpus.
"""

import subprocess

import pytest

import toolchain
from scry.codegen import generator
from scry.config import load_config
from scry.parsing.introspect import Introspector
from scry.runtime import memory
from scry.ui import tree

CPP = toolchain.ROOT / "tests" / "cpp"
CORPUS = sorted((toolchain.ROOT / "Data" / "corpus").glob("[0-9]*.hpp"))


def _lignes(header, tmp_path):
    """Structures du header, et {(source, structure): [(nom, offset, valeur), ...]}."""
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths(tmp_path / "out") + toolchain.ini_castxml(),
                   encoding="utf-8")
    cfg = load_config(ini)
    structs = Introspector(cfg).parse(str(header))
    generator.generate(structs, cfg)
    exe = tmp_path / toolchain.exe_name("valeurs")
    toolchain.check(toolchain.compile_exe(
        [CPP / "valeurs.cpp"], exe, includes=[tmp_path / "out", header.parent],
        external=[CPP / "imgui_factice"], werror=False))
    run = subprocess.run([str(exe)], capture_output=True, timeout=60)
    assert run.returncode == 0
    vues = {}
    for ligne in run.stdout.decode("utf-8", "replace").replace("\r\n", "\n").split("\n"):
        if ligne.startswith("@"):
            vue = vues[tuple(ligne[1:].split(" ", 1))] = []
        elif ligne.startswith("\t"):
            _, nom, _type, offset, _taille, valeur = ligne.split("\t")
            vue.append((nom, int(offset), valeur))
    return structs, vues


@toolchain.needs_toolchain
def test_valeurs_ecrites_par_le_compilateur(tmp_path):
    _, vues = _lignes(toolchain.ROOT / "Data" / "corpus" / "17_valeurs_de_tableaux.hpp", tmp_path)
    lignes = vues["instance", "valeurs::Tableaux"]
    noms = {nom.split("[")[0]: valeur for nom, _, valeur in lignes}
    assert noms["gains"] == "[1.5, -2, 3.25, 0]"
    assert noms["matrice"] == "[[1, 2, 3], [-4, 5, 6]]"
    assert noms["modes"] == "[Marche (1), Auto (200), Arret (0)]"
    assert noms["noms"] == '["ab", "cd"]'
    assert noms["trame"] == '"AB"'
    assert noms["voyants"] == "[true, false]"
    assert noms["dix"] == "[0, 1, 2, 3, 4, 5, 6, 7, ...]"
    assert noms["points"] == ""
    assert noms["poids"] == "[0.25, -8]"
    assert noms["fin"] == "42"
    # Les elements, chacun a son offset.
    assert [ligne for ligne in lignes if ligne[1] < 16][2:] == [
        ("[0]", 0, "1.5"), ("[1]", 4, "-2"), ("[2]", 8, "3.25"), ("[3]", 12, "0")]
    assert ("[0]", 28, "-4") in lignes and ("[1]", 32, "5") in lignes
    # Un tableau de 5000 : 4096 lignes, puis une seule pour dire ce qui manque.
    assert sum(nom == "..." for nom, _, _ in lignes) == 1


def _python(struct):
    source = memory.BufferSource(memory.make_demo_buffer(struct))
    out = []

    def visite(noeud):
        if noeud.field is not None and not noeud.field.is_static:
            out.append((noeud.label, noeud.offset, memory.decode(source, noeud.field) or ""))
        for enfant in noeud.children:
            visite(enfant)

    for enfant in tree.build_tree(struct).children:
        visite(enfant)
    return out


@toolchain.needs_toolchain
@pytest.mark.parametrize("header", CORPUS, ids=[h.name for h in CORPUS])
def test_memes_valeurs_que_l_ihm_python(tmp_path, header):
    structs, vues = _lignes(header, tmp_path)
    assert structs
    for struct in structs:
        cpp = set(vues["demo", struct.name][1:])
        python = _python(struct)
        # Un char s'ecrit '%c' en C++ et repr() en Python : les octets non imprimables du
        # motif de demo different par nature, seule la place est comparee.
        ecarts = [ligne for ligne in python if ligne not in cpp and "'" not in ligne[2]
                  and '"' not in ligne[2]]
        assert ecarts == [], struct.name
        places = {(nom, offset) for nom, offset, _ in cpp}
        assert {(nom, offset) for nom, offset, _ in python} <= places, struct.name
