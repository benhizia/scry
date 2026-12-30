"""Tableaux const et volatile a plusieurs dimensions, confrontes au compilateur.

pygccxml (declarations.remove_cv) y perd une dimension : 'const char noms[3][4]' etait
decrit sur 3 octets, le reste passait pour du padding, et le .rvndesc annoncait 3 elements.
"""

import re

import pytest

import toolchain
from scry import model
from scry.codegen import raven
from scry.config import load_config
from scry.parsing.introspect import Introspector
from scry.runtime import memory

HEADER = toolchain.ROOT / "Data" / "corpus" / "16_tableaux_qualifies.hpp"


@pytest.fixture(scope="module")
def structs(tmp_path_factory):
    if toolchain.CASTXML is None:
        pytest.skip("castxml absent")
    ini = tmp_path_factory.mktemp("qualifies") / "scry.ini"
    ini.write_text(toolchain.ini_paths() + toolchain.ini_castxml(), encoding="utf-8")
    return {s.name.split("::")[-1]: s
            for s in Introspector(load_config(ini)).parse(str(HEADER))}


@toolchain.needs_toolchain
def test_places_et_tailles_du_compilateur(structs, tmp_path):
    lignes = []
    for nom in ("Tableaux", "Temoin"):
        for f in structs[nom].fields:
            lignes.append('    std::printf("%s.%s %%zu %%zu %%zu\\n", offsetof(qualifies::%s, %s), '
                          'sizeof(S%s::%s), sizeof(std::remove_all_extents_t<decltype(S%s::%s)>));'
                          % (nom, f.name, nom, f.name, nom, f.name, nom, f.name))
    source = tmp_path / "vrai.cpp"
    source.write_text('#include "%s"\n#include <cstddef>\n#include <cstdio>\n'
                      "#include <type_traits>\n"
                      "using STableaux = qualifies::Tableaux;\nusing STemoin = qualifies::Temoin;\n"
                      "int main() {\n%s\n}\n" % (HEADER.as_posix(), "\n".join(lignes)),
                      encoding="utf-8")
    exe = tmp_path / toolchain.exe_name("vrai")
    toolchain.check(toolchain.compile_exe([source], exe, werror=False))
    vrai = dict(re.findall(r"^(\S+) (.+)$", toolchain.check([exe]).stdout, re.M))
    lu = {"%s.%s" % (nom, f.name): "%d %d %d" % (f.abs_offset, f.size, model.element_size(f))
          for nom in ("Tableaux", "Temoin") for f in structs[nom].fields}
    assert lu == vrai and len(lu) == 26


def test_les_elements_se_decrivent_comme_sans_qualificatif(structs):
    def forme(f):
        return f.name, f.size, f.array_len, f.elem_type, f.elem_kind, model.element_count(f)
    assert [forme(f) for f in structs["Tableaux"].fields] \
        == [forme(f) for f in structs["Temoin"].fields]
    assert structs["Tableaux"].padding_spans() == structs["Temoin"].padding_spans()
    # Le const reste connu.
    const = {f.name for f in structs["Tableaux"].fields if f.is_const}
    assert const == {f.name for f in structs["Tableaux"].fields} - {"mesures", "fin"}


def test_valeurs(structs):
    champs = {f.name: f for f in structs["Tableaux"].fields}
    octets = bytearray(structs["Tableaux"].size)
    octets[0:12] = b"ab\0\0cd\0\0ef\0\0"
    source = memory.BufferSource(bytes(octets))
    assert memory.decode(source, champs["noms"]) == '["ab", "cd", "ef"]'
    assert memory.decode(source, champs["mesures"]) == "[[0, 0, 0], [0, 0, 0]]"


def test_rvndesc(structs):
    def champs(nom):
        texte = raven.build(raven.select_types([structs[nom]], [structs[nom].name]))[0]
        return [ligne for ligne in texte.splitlines() if ligne.startswith("field ")]
    lignes = champs("Tableaux")
    assert lignes == champs("Temoin")
    # nature, offset, taille d'element, nombre d'elements, enum, unite, nom
    attendu = {"noms": "int 0 1 12 -1 -", "mesures": "int 12 2 6 -1 mV",
               "registres": "int 24 4 4 -1 -", "cube": "float 40 4 24 -1 m"}
    lu = {ligne.split()[-1]: " ".join(ligne.split()[3:9]) for ligne in lignes}
    assert {nom: lu[nom] for nom in attendu} == attendu
