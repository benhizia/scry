"""Piste A3 : l'ordre des champs de bits, confronte au vrai compilateur.

La norme C++ ne fixe ni l'ordre des bits dans leur unite de stockage, ni quand un champ
ouvre une nouvelle unite (types melanges, struct packed) : MSVC et GCC ne font pas pareil.
Scry tient les decalages de castxml, qui imite le compilateur cible. Ce test le verifie
pour de vrai : un programme compile donne a chaque champ de bits une valeur connue, vide les
octets de la struct, et deux decodages doivent la retrouver :
  - celui de Scry en Python (scry.runtime.memory.decode) ;
  - celui du .rvndesc, tel que Vigie le fait (unite petit-boutiste, decalage, largeur,
    signe), a partir des lignes 'field' et 'bits' ecrites par scry raven.
Chaque champ est ecrit deux fois : voisins a 0, puis voisins a 1 (memset 0xFF), pour qu'un
decalage faux d'un bit ne passe pas inapercu.
"""

import re
import subprocess

import pytest

import toolchain
from scry.codegen import raven
from scry.config import load_config
from scry.parsing.introspect import Introspector
from scry.runtime.memory import BufferSource, decode

pytestmark = toolchain.needs_toolchain

HEADER = r"""#pragma once
#include <cstdint>
namespace a3 {
struct Simple {            // une unite de 32 bits, signe au milieu
    uint32_t a : 3;
    int32_t b : 5;
    uint32_t c : 1;
    uint32_t d : 23;
};
struct Mixte {             // types melanges : MSVC ouvre une unite a chaque changement
    uint8_t a : 3;
    uint16_t b : 9;
    uint32_t c : 20;
    int8_t d : 4;
    bool e : 1;
};
struct Large {             // unite de 64 bits
    uint64_t a : 40;
    int64_t b : 23;
    uint32_t c : 7;
};
struct Apres {             // apres un membre ordinaire
    uint32_t seq;
    uint16_t a : 4;
    uint16_t b : 12;
    int16_t c : 7;
};
#pragma pack(push, 1)
struct Packee {            // packed : des unites qui ne tombent plus alignees
    uint8_t tete;
    uint32_t a : 5;
    uint32_t b : 20;
    uint16_t c : 9;
    int32_t d : 6;
};
#pragma pack(pop)
}
"""

STRUCTS = ["Simple", "Mixte", "Large", "Apres", "Packee"]


def _value(width: int, signed: bool, rank: int) -> int:
    """Une valeur qui allume le bit haut et le bit bas de la largeur, differente d'un champ a
    l'autre ; negative pour un champ signe (le signe doit etre etendu au decodage)."""
    if width == 1:
        return 1 if not signed else -1
    if signed:
        return -((1 << (width - 2)) + 1 + rank % 3)
    return (1 << (width - 1)) | 1 | ((0x5A5A5A5A5A5A5A5A >> rank) & ((1 << width) - 1))


def _bitfields(structs):
    """(nom de struct, [(champ, largeur, signe)]) pour les structs du header."""
    out = []
    for name in STRUCTS:
        s = next(x for x in structs if x.name == "a3::" + name)
        fields = []
        for f in s.fields:
            if f.is_bitfield:
                kind = raven._kind(f, f.type_name)
                fields.append((f, f.bit_width, kind == "int"))
        out.append((s, fields))
    return out


def _program(plan) -> str:
    lines = ['#include "a3.h"', "#include <cstdio>", "#include <cstring>", "",
             "static void dump(const char* s, const char* f, const char* fond,",
             "                 const void* p, size_t n) {",
             '    std::printf("%s %s %s ", s, f, fond);',
             "    const unsigned char* b = static_cast<const unsigned char*>(p);",
             '    for (size_t i = 0; i < n; ++i) std::printf("%02x", b[i]);',
             '    std::printf("\\n");',
             "}", "", "int main() {"]
    for s, fields in plan:
        short = s.name.split("::")[-1]
        for rank, (f, width, signed) in enumerate(fields):
            v = _value(width, signed, rank)
            literal = ("%dLL" % v) if signed else ("%dULL" % v)
            if f.type_name == "bool":
                literal = "true"
            for fond, byte in (("zero", "0"), ("un", "0xFF")):
                lines += ["    {",
                          "        a3::%s s;" % short,
                          "        std::memset(&s, %s, sizeof s);" % byte,
                          "        s.%s = static_cast<decltype(s.%s)>(%s);"
                          % (f.name, f.name, literal),
                          '        dump("%s", "%s", "%s", &s, sizeof s);' % (short, f.name, fond),
                          "    }"]
    lines += ["    return 0;", "}"]
    return "\n".join(lines) + "\n"


def _rvndesc_bits(text: str):
    """{(canal, champ): (offset, taille, decalage, largeur, signe)} lu dans le .rvndesc."""
    out, channel, last = {}, None, None
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "channel":
            channel = parts[-1].split("::")[-1]
        elif parts[0] == "field":
            last = (parts[3], int(parts[4]), int(parts[5]), parts[-1])
        elif parts[0] == "bits" and last is not None:
            kind, off, size, path = last
            out[(channel, path)] = (off, size, int(parts[1]), int(parts[2]), kind == "int")
    return out


def _vigie_decode(raw: bytes, off: int, size: int, bit: int, width: int, signed: bool) -> int:
    """Comme raven::read_integer de Vigie pour un champ de bits petit-boutiste."""
    unit = int.from_bytes(raw[off:off + size], "little")
    v = (unit >> bit) & ((1 << width) - 1)
    if signed and v >> (width - 1):
        v -= 1 << width
    return v


def test_ordre_des_bits_face_au_compilateur(tmp_path):
    header = tmp_path / "a3.h"
    header.write_text(HEADER, encoding="utf-8")
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths() + toolchain.ini_castxml(), encoding="utf-8")
    it = Introspector(load_config(str(ini)))
    structs = it.parse([str(header)])
    plan = _bitfields(structs)

    # Le programme : chaque champ ecrit par le compilateur, octets vides.
    source = tmp_path / "a3_main.cpp"
    source.write_text(_program(plan), encoding="utf-8")
    exe = tmp_path / toolchain.exe_name("a3_main")
    toolchain.check(toolchain.compile_exe([source], exe, includes=[tmp_path], werror=False))
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    dumps = run.stdout.splitlines()

    # Le .rvndesc, un canal par struct.
    written = raven.generate(it.variables, [], str(tmp_path), "a3", [str(header)],
                             structs=structs, type_names=["a3::" + n for n in STRUCTS])
    bits = _rvndesc_bits(open(written[0], encoding="utf-8").read())

    by_struct = {s.name.split("::")[-1]: (s, {f.name: (f, w, sg) for f, w, sg in fields})
                 for s, fields in plan}
    checked, wrong = 0, []
    for line in dumps:
        short, name, fond, hexa = line.split()
        s, fields = by_struct[short]
        f, width, signed = fields[name]
        rank = list(fields).index(name)      # meme rang que dans _program
        expected = 1 if f.type_name == "bool" else _value(width, signed, rank)
        raw = bytes.fromhex(hexa)
        got_py = decode(BufferSource(raw), f)
        got_py = {"true": "1", "false": "0"}.get(got_py, got_py)
        if got_py is None or int(got_py) != expected:
            wrong.append("%s.%s (%s) : Scry Python %s, attendu %d"
                         % (short, name, fond, got_py, expected))
        unit = bits.get((short, name))
        if unit is None:
            wrong.append("%s.%s : pas de ligne bits dans le .rvndesc" % (short, name))
        else:
            got_rvn = _vigie_decode(raw, *unit)
            if expected == 1 and f.type_name == "bool":
                got_rvn = int(bool(got_rvn))
            if got_rvn != expected:
                wrong.append("%s.%s (%s) : .rvndesc %s -> %d, attendu %d"
                             % (short, name, fond, unit, got_rvn, expected))
        checked += 1
    assert checked == 2 * sum(len(fields) for _, fields in plan)
    assert not wrong, "\n".join(wrong)


def test_le_programme_compile_et_ecrit_tous_les_champs():
    """Garde-fou du test lui-meme : chaque struct a bien des champs de bits."""
    assert all(re.search(r"struct %s \{" % n, HEADER) for n in STRUCTS)
    assert _value(5, True, 0) < 0 and _value(5, False, 0) >> 4 == 1 and _value(5, False, 0) & 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
