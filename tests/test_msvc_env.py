"""Detection de Visual Studio et environnement vcvars, sans Visual Studio.

Ce code ne tourne vraiment que sous Windows, ou la CI ne le couvre que par
les tests d'integration. Ici on fabrique l'arborescence d'une installation
VS dans un dossier temporaire et on remplace les sous-processus : les
choix (toolset epingle ou par defaut, script vcvars, memoire de
l'environnement) se verifient partout.
"""

import os
import subprocess

import pytest

import toolchain
from scry import verify
from scry.config import load_config
from scry.parsing import msvc_env
from scry.parsing.introspect import Introspector


@pytest.fixture
def vs(tmp_path):
    root = tmp_path / "VS"
    for version in ("14.29.30133", "14.38.33130", "14.40.33807"):
        cl = root / "VC" / "Tools" / "MSVC" / version / "bin" / "Hostx64" / "x64" / "cl.exe"
        cl.parent.mkdir(parents=True)
        cl.write_text("")
    build = root / "VC" / "Auxiliary" / "Build"
    build.mkdir(parents=True)
    (build / "vcvars64.bat").write_text("")
    return root


# -- toolset ------------------------------------------------------------------
def test_toolset_par_defaut_lu_dans_le_fichier_de_vs(vs):
    (vs / "VC" / "Auxiliary" / "Build" / "Microsoft.VCToolsVersion.default.txt") \
        .write_text("14.38.33130\n", encoding="utf-8")
    assert msvc_env.find_toolset(vs) == "14.38.33130"


def test_toolset_sans_fichier_par_defaut_le_plus_recent(vs):
    assert msvc_env.find_toolset(vs) == "14.40.33807"


def test_toolset_epingle_par_prefixe(vs):
    assert msvc_env.find_toolset(vs, "14.38") == "14.38.33130"
    assert msvc_env.find_toolset(vs, "14.2") == "14.29.30133"


def test_toolset_epingle_absent_liste_les_disponibles(vs):
    with pytest.raises(msvc_env.MsvcNotFound, match="14.99 absent.*14.29.30133"):
        msvc_env.find_toolset(vs, "14.99")


def test_aucun_toolset(tmp_path):
    (tmp_path / "VC" / "Tools" / "MSVC").mkdir(parents=True)
    with pytest.raises(msvc_env.MsvcNotFound, match="Aucun toolset"):
        msvc_env.find_toolset(tmp_path)


def test_find_cl(vs):
    assert msvc_env.find_cl(vs, "14.40.33807").name == "cl.exe"
    with pytest.raises(msvc_env.MsvcNotFound, match="cl.exe introuvable"):
        msvc_env.find_cl(vs, "14.40.33807", arch="arm64")


# -- vswhere ------------------------------------------------------------------
def test_vswhere_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(msvc_env, "VSWHERE", tmp_path / "vswhere.exe")
    with pytest.raises(msvc_env.MsvcNotFound, match="vswhere.exe introuvable"):
        msvc_env.find_vs_root()


def test_vswhere_sans_installation_cpp(tmp_path, monkeypatch):
    exe = tmp_path / "vswhere.exe"
    exe.write_text("")
    monkeypatch.setattr(msvc_env, "VSWHERE", exe)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "\n")
    with pytest.raises(msvc_env.MsvcNotFound, match="Desktop development with C"):
        msvc_env.find_vs_root()


def test_vswhere_premiere_installation(tmp_path, monkeypatch):
    exe = tmp_path / "vswhere.exe"
    exe.write_text("")
    monkeypatch.setattr(msvc_env, "VSWHERE", exe)
    monkeypatch.setattr(subprocess, "check_output",
                        lambda *a, **k: "C:\\VS\\2022\r\nC:\\VS\\2019\r\n")
    assert str(msvc_env.find_vs_root()) == "C:\\VS\\2022"


# -- options de cl ------------------------------------------------------------
@pytest.mark.parametrize("std, flag", [
    ("c++17", "/std:c++17"), ("gnu++20", "/std:c++20"), ("C++14", "/std:c++14"),
    ("c++23", "/std:c++latest"),
])
def test_cl_std_flag(std, flag):
    assert msvc_env._cl_std_flag(std) == flag


def test_cl_command_pour_castxml():
    # Une fois entoure de guillemets par pygccxml : "(" "cl.exe" /std:c++17 /MDd ")"
    assert msvc_env._cl_command("C:/cl.exe", "c++17", " /MDd ") == \
        '(" "C:/cl.exe" /std:c++17 /MDd ")'
    assert msvc_env._cl_command("C:/cl.exe", "c++20") == '(" "C:/cl.exe" /std:c++20 ")'


# -- vcvars -------------------------------------------------------------------
@pytest.fixture
def vcvars(monkeypatch):
    """check_output remplace : compte les appels, rend un environnement vcvars."""
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        return "INCLUDE=C:\\a;C:\\b\nLIB=C:\\lib\nligne sans egal\n"

    monkeypatch.setattr(subprocess, "check_output", fake)
    monkeypatch.setattr(msvc_env, "_VCVARS_APPLIED", {})
    monkeypatch.delenv("INCLUDE", raising=False)
    monkeypatch.delenv("LIB", raising=False)
    monkeypatch.setenv(msvc_env._VCVARS_MARK, "")
    return calls


def test_vcvars_applique_une_seule_fois(vs, vcvars):
    changed = msvc_env.apply_vcvars(vs, "x64", "")
    assert changed == {"INCLUDE": "C:\\a;C:\\b", "LIB": "C:\\lib"}
    assert os.environ["INCLUDE"] == "C:\\a;C:\\b"
    assert msvc_env.apply_vcvars(vs, "x64", "") is changed
    assert len(vcvars) == 1
    assert "vcvars64.bat" in vcvars[0] and "-vcvars_ver" not in vcvars[0]


def test_vcvars_toolset_epingle(vs, vcvars):
    msvc_env.apply_vcvars(vs, "x64", "14.38")
    assert "-vcvars_ver=14.38" in vcvars[0]


def test_vcvars_script_absent(vs, vcvars):
    with pytest.raises(msvc_env.MsvcNotFound, match="vcvars32.bat"):
        msvc_env.apply_vcvars(vs, "x86")


def test_vcvars_sans_include(vs, monkeypatch):
    # apply_vcvars ecrit dans os.environ : PATH doit etre restaure apres le test.
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "PATH=x\n")
    monkeypatch.setattr(msvc_env, "_VCVARS_APPLIED", {})
    monkeypatch.delenv("INCLUDE", raising=False)
    with pytest.raises(msvc_env.MsvcNotFound, match="INCLUDE"):
        msvc_env.apply_vcvars(vs)


# -- chaine complete ----------------------------------------------------------
def test_prepare_cl_et_configuration_castxml(vs, vcvars, tmp_path, monkeypatch):
    castxml = tmp_path / "castxml.exe"
    castxml.write_text("")
    ini = tmp_path / "scry.ini"
    ini.write_text("[paths]\ncastxml = %s\n[castxml]\ntoolset = 14.38\ncl_flags = /MDd\n"
                   % castxml.as_posix(), encoding="utf-8")
    cfg = load_config(ini)
    monkeypatch.setattr(msvc_env, "find_vs_root", lambda pinned: vs)

    cl = msvc_env.prepare_cl(cfg)
    assert cl.parts[-5] == "14.38.33130"

    xml = msvc_env.build_castxml_config(cfg, cflags="-std=c++17 -DX")
    assert xml.xml_generator_path == str(castxml)
    assert xml.compiler == "msvc"
    assert "/MDd" in xml.compiler_path and "14.38.33130" in xml.compiler_path
    assert xml.cflags == "-std=c++17 -DX"      # les surcharges priment


def test_diagnostic_sans_visual_studio(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(msvc_env, "VSWHERE", tmp_path / "vswhere.exe")
    ini = tmp_path / "scry.ini"
    ini.write_text("", encoding="utf-8")
    assert msvc_env.main(load_config(ini)) == 1
    assert "[MSVC] vswhere.exe introuvable" in capsys.readouterr().out


# -- revue de decembre 2026, point 6 -------------------------------------------
def test_toolsets_tries_comme_des_versions(vs):
    """14.100 vient apres 14.99 : trie comme des chaines, il passait avant."""
    for version in ("14.99.0", "14.100.1"):
        (vs / "VC" / "Tools" / "MSVC" / version).mkdir()
    assert msvc_env.find_toolset(vs) == "14.100.1"
    (vs / "VC" / "Tools" / "MSVC" / "14.9.1").mkdir()
    assert msvc_env.find_toolset(vs, "14.9") == "14.99.0"


@pytest.mark.parametrize("arch, host, script", [
    ("x64", "Hostx64", "vcvars64.bat"),
    ("x86", "Hostx64", "vcvars32.bat"),
    ("arm64", "Hostx64", "vcvarsamd64_arm64.bat"),
    ("arm64", "Hostarm64", "vcvarsarm64.bat"),
    ("x64", "Hostx86", "vcvarsx86_amd64.bat"),
])
def test_script_vcvars_selon_cible_et_hote(arch, host, script):
    assert msvc_env.vcvars_script(arch, host) == script


def test_arch_inconnue_refusee():
    with pytest.raises(msvc_env.MsvcNotFound, match="arch"):
        msvc_env.vcvars_script("mips")


def test_arm64_ne_charge_plus_vcvars32(vs, monkeypatch):
    monkeypatch.setattr(msvc_env, "_VCVARS_APPLIED", {})
    with pytest.raises(msvc_env.MsvcNotFound, match="vcvarsamd64_arm64.bat"):
        msvc_env.apply_vcvars(vs, "arm64")


# -- decembre 2026 : deux Visual Studio cote a cote, C++20, scry audit ----------
def test_toolset_epingle_dans_un_autre_visual_studio(tmp_path, monkeypatch):
    """VS 2026 est le plus recent, mais le projet se compile avec le 14.44 de VS 2022."""
    exe = tmp_path / "vswhere.exe"
    exe.write_text("")
    for vs_name, version in (("18", "14.51.36231"), ("2022", "14.44.35207")):
        (tmp_path / vs_name / "VC" / "Tools" / "MSVC" / version).mkdir(parents=True)
    monkeypatch.setattr(msvc_env, "VSWHERE", exe)
    monkeypatch.setattr(subprocess, "check_output",
                        lambda *a, **k: "%s\r\n%s\r\n" % (tmp_path / "18", tmp_path / "2022"))
    assert msvc_env.find_vs_root().name == "18"
    assert msvc_env.find_vs_root("14.44").name == "2022"
    assert msvc_env.find_vs_root("14.99").name == "18"      # absent partout : find_toolset le dit


def test_vcvars_herite_du_processus_parent(vs, vcvars, monkeypatch):
    msvc_env.apply_vcvars(vs)
    monkeypatch.setattr(msvc_env, "_VCVARS_APPLIED", {})    # comme dans un processus fils
    assert msvc_env.apply_vcvars(vs) == {}
    assert len(vcvars) == 1
    msvc_env.apply_vcvars(vs, "x64", "14.38")               # un autre toolset : a charger
    assert len(vcvars) == 2


@toolchain.needs_toolchain
@pytest.mark.skipif(not toolchain.IS_MSVC, reason="la STL de MSVC, avec cl")
def test_la_stl_de_msvc_se_lit_en_cxx20(tmp_path):
    """castxml s'y presente comme cl, et des intrinseques que seul cl possede manquaient :
    aucun header qui inclut <string> n'etait lisible en C++20."""
    header = tmp_path / "vingt.h"
    header.write_text("#pragma once\n#include <atomic>\n#include <functional>\n"
                      "#include <optional>\n#include <span>\n#include <string>\n#include <thread>\n"
                      "struct V { std::string nom; std::span<int> vue; std::atomic<double> x; };\n",
                      encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths(output=(tmp_path / "out").as_posix())
                   + toolchain.ini_castxml(extra=["std = c++20"])
                   + toolchain.ini_verify("release"), encoding="utf-8")
    cfg = load_config(ini)
    structs = Introspector(cfg).parse(str(header))
    assert [(s.name, len(s.fields)) for s in structs] == [("V", 3)]
    _, results = verify.run(structs, cfg, verify.load_profiles(cfg))
    assert results[0].ok, results[0].errors
