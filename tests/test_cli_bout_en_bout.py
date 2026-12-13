"""scry producer, scry watch et scry viewer de bout en bout.

Revue de decembre 2026, recommandation 6 : cli.py restait le module le moins
couvert. Le producteur et le lecteur tournent pour de vrai (castxml, g++ ou
cl, memoire partagee). Le visualiseur ne se compile qu'avec MSVC : hors
Windows, son aiguillage (compilation, echec, lancement) est verifie avec une
compilation simulee.
"""

import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

import toolchain
from scry import cli, producer
from scry.config import load_config
from scry.runtime import shm

HEADER_H = """#pragma once
#include <cstdint>
namespace demo {
struct Etat { std::int32_t compteur; float vitesse; char nom[8]; };
struct Autre { double x; };
}
"""


def _ini(tmp_path, segment):
    (tmp_path / "demo.h").write_text(HEADER_H, encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(
        toolchain.ini_paths(headers="demo.h", output="out", cache="off")
        + toolchain.ini_castxml()
        + "[shm]\nname = %s\nbuild_dir = build\n" % segment, encoding="utf-8")
    return str(ini)


def _wait_for(name, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            src = shm.ShmChannelSource(name)
            if src.available:
                src.close()
                return
            src.close()
        except shm.ShmError:
            pass
        time.sleep(0.05)
    raise AssertionError("segment %s jamais publie" % name)


@pytest.fixture
def segment():
    return "scry_cli_%s" % uuid.uuid4().hex[:8]


# ---------------------------------------------------------------------------
# scry producer
# ---------------------------------------------------------------------------
@toolchain.needs_toolchain
def test_producer_run_lance_le_producteur_jusqu_au_bout(tmp_path, segment, monkeypatch,
                                                         capsys):
    """--run lance le vrai producteur avec --name et --struct. Il tournerait sans
    fin : on lui ajoute --count pour qu'il s'arrete seul, et on garde son code."""
    ini = _ini(tmp_path, segment)
    vu = []
    real_call = subprocess.call

    def call(cmd, *a, **kw):
        vu.append(list(cmd))
        return real_call(list(cmd) + ["--count", "3", "--period", "1"], *a, **kw)

    monkeypatch.setattr(subprocess, "call", call)
    assert cli.main(["producer", "-c", ini, "--run", "--struct", "demo::Autre",
                     "--name", segment]) == 0
    assert vu and vu[0][1:] == ["--name", segment, "--struct", "demo::Autre"]
    assert Path(vu[0][0]).exists()
    assert "Producteur :" in capsys.readouterr().out


@toolchain.needs_toolchain
def test_producer_sans_run_dit_comment_le_lancer(tmp_path, segment, capsys):
    assert cli.main(["producer", "-c", _ini(tmp_path, segment)]) == 0
    out = capsys.readouterr().out
    assert "Lancer :" in out and segment in out


def test_producer_erreur_de_compilation(tmp_path, monkeypatch, capsys):
    ini = tmp_path / "scry.ini"
    ini.write_text("[castxml]\ncompiler = gcc\n", encoding="utf-8")

    class _It:
        report = type("R", (), {"lines": staticmethod(lambda verbose=False: [])})()

        def parse(self, header=None):
            return []

    def echoue(*a, **kw):
        raise producer.ProducerError("g++ : erreur simulee")

    monkeypatch.setattr(cli, "_introspector", lambda args, cfg: _It())
    monkeypatch.setattr(producer, "build", echoue)
    assert cli.main(["producer", "-c", str(ini)]) == 1
    assert "erreur simulee" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# scry watch
# ---------------------------------------------------------------------------
@toolchain.needs_toolchain
def test_watch_segment_absent(tmp_path, segment, capsys):
    assert cli.main(["watch", "--once", "-c", _ini(tmp_path, segment)]) == 1
    assert "[erreur]" in capsys.readouterr().err


@pytest.fixture
def producteur(tmp_path, segment):
    """Producteur compile par 'scry producer', lance en tache de fond."""
    if toolchain.CASTXML is None or toolchain.KIND is None:
        pytest.skip("castxml ou compilateur C++ absent")
    ini = _ini(tmp_path, segment)
    assert cli.main(["producer", "-c", ini]) == 0
    exe = producer.exe_path(load_config(ini))
    proc = subprocess.Popen([str(exe), "--period", "20"], stdout=subprocess.PIPE)
    try:
        _wait_for(segment)
        yield ini
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_watch_structure_inconnue(producteur, capsys):
    capsys.readouterr()
    assert cli.main(["watch", "--once", "-c", producteur, "--struct", "demo::Absente"]) == 1
    assert "[erreur]" in capsys.readouterr().err


def test_watch_en_continu_jusqu_a_ctrl_c(producteur, monkeypatch, capsys):
    """Sans --once : efface l'ecran, affiche, attend --interval, recommence ;
    Ctrl-C termine proprement (code 0)."""
    tours = []

    def sleep(s):
        tours.append(s)
        if len(tours) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", sleep)
    capsys.readouterr()
    assert cli.main(["watch", "-c", producteur, "--interval", "0.25"]) == 0
    out = capsys.readouterr().out
    assert tours == [0.25, 0.25]
    assert out.count("\x1b[H\x1b[2J") == 2 and "demo::" in out and "publication" in out


# ---------------------------------------------------------------------------
# scry viewer (MSVC seulement : compilation simulee hors Windows)
# ---------------------------------------------------------------------------
@pytest.fixture
def viewer_msvc(tmp_path, monkeypatch):
    from scry.viewer import build as viewer_build
    ini = tmp_path / "scry.ini"
    ini.write_text("[castxml]\ncompiler = msvc\n", encoding="utf-8")

    class _It:
        report = type("R", (), {"lines": staticmethod(lambda verbose=False: [])})()

        def parse(self, header=None):
            return ["S1", "S2"]

    monkeypatch.setattr(cli, "_introspector", lambda args, cfg: _It())
    return str(ini), viewer_build


@pytest.mark.skipif(sys.platform == "win32", reason="compilation simulee hors Windows")
def test_viewer_compile_puis_lance(viewer_msvc, monkeypatch, capsys):
    ini, viewer_build = viewer_msvc
    appels = {}

    def build(structs, cfg, header=None, fetch=False):
        appels["build"] = (list(structs), fetch)
        return Path("scry_viewer.exe")

    monkeypatch.setattr(viewer_build, "build", build)
    monkeypatch.setattr(viewer_build, "launch", lambda exe: appels.setdefault("launch", exe))
    assert cli.main(["viewer", "-c", ini, "--run", "--fetch-imgui"]) == 0
    out = capsys.readouterr().out
    assert appels["build"] == (["S1", "S2"], True)
    assert appels["launch"] == Path("scry_viewer.exe")
    assert "Visualiseur : scry_viewer.exe  (2 structures)" in out and "Lance." in out


@pytest.mark.skipif(sys.platform == "win32", reason="compilation simulee hors Windows")
def test_viewer_sans_run_ne_lance_rien(viewer_msvc, monkeypatch, capsys):
    ini, viewer_build = viewer_msvc
    monkeypatch.setattr(viewer_build, "build", lambda *a, **kw: Path("v.exe"))
    monkeypatch.setattr(viewer_build, "launch", lambda exe: pytest.fail("lance sans --run"))
    assert cli.main(["viewer", "-c", ini]) == 0
    assert "Lance." not in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="compilation simulee hors Windows")
def test_viewer_erreur_de_compilation(viewer_msvc, monkeypatch, capsys):
    ini, viewer_build = viewer_msvc

    def echoue(*a, **kw):
        raise viewer_build.ViewerError("Dear ImGui absent")

    monkeypatch.setattr(viewer_build, "build", echoue)
    assert cli.main(["viewer", "-c", ini]) == 1
    assert "Dear ImGui absent" in capsys.readouterr().err
