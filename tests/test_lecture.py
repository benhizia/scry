"""read.generated.h : les fonctions de lecture servent sans ImGui, ni header source."""

import re

import toolchain

from scry import model
from scry.codegen import generator
from scry.config import load_config


def _genere(tmp_path, dossier, namespace="scry"):
    ini = tmp_path / (dossier + ".ini")
    ini.write_text("[paths]\noutput = %s\n[codegen]\nnamespace = %s\n" % (dossier, namespace),
                   encoding="utf-8")
    generator.generate([model.Struct(name="A", size=4, align=4, header="a.h")], load_config(ini))
    return tmp_path / dossier


def test_lecture_n_inclut_que_la_bibliotheque_standard(tmp_path):
    out = _genere(tmp_path, "gen")
    texte = (out / "read.generated.h").read_text(encoding="utf-8")
    assert re.findall(r'#include (.*)', texte) == [
        "<cstddef>", "<cstdint>", "<cstring>", "<type_traits>"]
    # Le rendu ImGui s'en sert, et ne les redefinit pas.
    rendu = (out / "introspection.generated.h").read_text(encoding="utf-8")
    assert '#include "read.generated.h"' in rendu
    assert "read_at(const std::uint8_t* base" not in rendu


@toolchain.needs_cxx
def test_lecture_compile_seule_et_lit_juste(tmp_path):
    """Deux dossiers generes dans le meme programme : meme espace de noms, puis un autre."""
    for dossier, namespace in (("un", "scry"), ("deux", "scry"), ("trois", "autre")):
        _genere(tmp_path, dossier, namespace)
    source = tmp_path / "lecture.cpp"
    source.write_text("""
#include "un/read.generated.h"
#include "deux/read.generated.h"
#include "trois/read.generated.h"
#include <cstdio>
struct Message { std::uint32_t numero; float altitude; std::uint32_t fix : 3, satellites : 5; };
int main() {
    Message m{};
    m.numero = 7; m.altitude = 120.5f; m.fix = 2; m.satellites = 12;
    std::uint8_t octets[sizeof(Message) + 1];
    std::uint8_t* base = octets + 1;                 // volontairement mal aligne
    std::memcpy(base, &m, sizeof m);
    Message copie{};
    std::memcpy(&copie, base, sizeof copie);
    const bool juste = scry::read_at<std::uint32_t>(base, 0) == 7
        && autre::read_at<float>(base, 4) == 120.5f
        && scry::read_bits(base, 8, 4, 3, 5) == 12
        && copie.altitude == 120.5f && copie.satellites == 12;
    std::printf("%d\\n", juste ? 1 : 0);
    return juste ? 0 : 1;
}
""", encoding="utf-8")
    exe = tmp_path / toolchain.exe_name("lecture")
    toolchain.check(toolchain.compile_exe([source], exe))
    assert toolchain.check([str(exe)]).stdout.strip() == "1"
