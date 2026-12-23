"""Structures au hasard (structures_alea.py), et les defauts qu'elles ont montres.

Quelques lots seulement, toujours les memes : assez pour une regression. Pour chercher du neuf,
lancer 'python tests/structures_alea.py --lots 200 --graine <au choix>'.
"""

import re
from pathlib import Path

import pytest

import structures_alea
import toolchain
from scry import diff, model
from scry.codegen import generator, raven
from scry.config import load_config
from scry.parsing.introspect import Introspector
from scry.runtime import memory

ROOT = Path(__file__).resolve().parent.parent
ALIAS = ROOT / "Data" / "corpus" / "15_alias_et_bits.hpp"
TEMPLATE = ROOT / "src" / "scry" / "codegen" / "templates" / "introspection.h.j2"


@toolchain.needs_toolchain
@pytest.mark.parametrize("graine", [1, 2, 3])
def test_scry_d_accord_avec_le_compilateur(tmp_path, graine):
    ecarts = structures_alea.essaie(structures_alea.Tirage(graine).lot(), tmp_path)
    assert not ecarts


@pytest.fixture(scope="module")
def alias(tmp_path_factory):
    if toolchain.CASTXML is None or toolchain.KIND is None:
        pytest.skip("castxml ou compilateur absent")
    d = tmp_path_factory.mktemp("alias")
    ini = d / "scry.ini"
    ini.write_text(toolchain.ini_paths(output=(d / "out").as_posix())
                   + toolchain.ini_castxml(), encoding="utf-8")
    return {s.name.split("::")[-1]: s for s in Introspector(load_config(ini)).parse(str(ALIAS))}


def _natures(struct):
    texte = raven.build(raven.select_types([struct], [struct.name]))[0]
    return {ligne.split()[-1]: ligne.split()[3] for ligne in texte.splitlines()
            if ligne.startswith("field ")}


def test_un_alias_garde_la_nature_de_son_type(alias):
    # 'typedef float Vitesse' etait decrit comme un entier, et l'IHM n'affichait rien.
    natures = _natures(alias["Mesure"])
    assert natures == {"vitesse": "float", "altitude": "uint", "valide": "bool", "cap": "float",
                       "paliers": "uint", "lettre": "uint", "symbole": "uint"}
    champs = {f.name: f for f in alias["Mesure"].fields}
    # Le nom du tiers reste celui que l'on montre.
    assert champs["vitesse"].type_name.endswith("alias::Vitesse")
    assert (champs["vitesse"].base_type, champs["cap"].base_type) == ("float", "float")
    octets = bytearray(alias["Mesure"].size)
    octets[0:4] = b"\x00\x00\x20\xc1"                               # -10.0f
    octets[champs["altitude"].abs_offset:champs["altitude"].abs_offset + 2] = b"\xff\xff"
    source = memory.BufferSource(bytes(octets))
    assert memory.decode(source, champs["vitesse"]) == "-10"
    assert memory.decode(source, champs["altitude"]) == "65535"


def test_le_cpp_genere_lit_le_type_reel(alias):
    # Sous Linux, read_at<std::_Hashtable<..., std::hash<string>, ...>::size_type> ne compilait pas.
    champs = {f.name: f for f in alias["Mesure"].fields}
    contexte = generator.field_context(champs["vitesse"])
    assert contexte["read_type"] == "float" and contexte["type"].endswith("alias::Vitesse")


def test_caracteres_unicode_ont_une_taille(alias):
    champs = {f.name: f for f in alias["Mesure"].fields}
    assert (champs["lettre"].kind, champs["lettre"].size) == (model.FUNDAMENTAL, 2)
    assert (champs["symbole"].kind, champs["symbole"].size) == (model.FUNDAMENTAL, 4)


def test_signe_des_champs_de_bits(alias):
    champs = {f.name: f for f in alias["Bits"].fields}
    assert "" not in champs                 # 'int : 6' n'est pas une donnee
    assert (champs["mode"].enum_base, champs["mode"].enum_unsigned) == ("unsigned int", True)
    assert not champs["ecart"].enum_unsigned
    natures = _natures(alias["Bits"])
    assert natures == {"entete": "uint", "mode": "uint", "ecart": "enum", "correction": "int",
                       "niveau": "uint", "fin": "bool"}

    def lit(nom, valeur):
        f = champs[nom]
        octets = bytearray(alias["Bits"].size)
        brut = (valeur & ((1 << f.bit_width) - 1)) << (8 * f.abs_offset + f.bit_offset)
        octets[:] = brut.to_bytes(len(octets), "little")
        return memory.decode(memory.BufferSource(bytes(octets)), f)

    assert lit("mode", 5) == "Panne (5)"
    assert lit("ecart", -1) == "Negatif (-1)"
    assert lit("correction", -3) == "-3"
    assert lit("niveau", 511) == "511"
    assert lit("fin", 1) == "true"


def test_un_alias_qui_change_de_type_se_voit():
    # Meme nom, meme taille : seuls les octets ne se lisent plus pareil.
    def struct(reel):
        f = model.Field(name="v", type_name="::Vitesse", kind=model.FUNDAMENTAL, size=4,
                        access_path="obj.v", base_type=reel)
        return model.Struct(name="S", size=4, align=4, fields=[f])

    avant, apres = struct("float"), struct("int")
    assert avant.layout_hash != apres.layout_hash

    def ecarts(a, b):
        return diff.compare({"structs": [a]}, {"structs": [b]}).structs

    assert [c[1:] for c in ecarts(avant.to_dict(), apres.to_dict())[0].changes] == [
        ("base_type", "float", "int")]
    # Un export d'avant base_type et enum_base ne donne pas de faux ecart.
    ancien = avant.to_dict()
    for cle in ("base_type", "enum_base"):
        del ancien["fields"][0][cle]
    assert not ecarts(ancien, avant.to_dict())


@toolchain.needs_cxx
def test_lecture_des_bits_dans_le_code_genere(tmp_path):
    """read_bits et read_sbits, telles que le visualiseur C++ les compile : une seule memoire de
    9 octets, tous les decalages, toutes les largeurs. Une page de garde n'est pas necessaire :
    la memoire est allouee a la taille juste, et le compteur d'octets lus est verifie."""
    texte = TEMPLATE.read_text(encoding="utf-8")
    debut = texte.index("inline unsigned long long read_bits(")
    fin = texte.index("namespace detail {", debut)
    fonctions = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", texte[debut:fin])
    # Un pointeur qui note le plus haut octet lu.
    fonctions = fonctions.replace("const std::uint8_t* base", "Suivi base")
    source = tmp_path / "bits.cpp"
    source.write_text("""
#include <cstddef>
#include <cstdint>
#include <cstdio>
static std::size_t g_haut;
struct Suivi {
    const std::uint8_t* p;
    std::uint8_t operator[](std::size_t i) const { if (i > g_haut) g_haut = i; return p[i]; }
};
""" + fonctions + """
int main() {
    const std::uint8_t m[9] = {0xA7, 0x3C, 0x51, 0xE8, 0x9D, 0x42, 0xFF, 0x06, 0xB3};
    int faux = 0;
    for (unsigned bit = 0; bit < 8; ++bit)
        for (unsigned large = 1; large <= 64; ++large) {
            unsigned long long vrai = 0;
            for (unsigned k = 0; k < large; ++k)
                vrai |= (unsigned long long)((m[(bit + k) / 8] >> ((bit + k) % 8)) & 1) << k;
            long long signe = (long long)vrai;
            if (large < 64 && ((vrai >> (large - 1)) & 1))
                signe = (long long)(vrai | (~0ull << large));
            g_haut = 0;
            faux += read_bits(Suivi{m}, 0, 4, bit, large) != vrai;
            faux += g_haut != (bit + large - 1) / 8;
            faux += read_sbits(Suivi{m}, 0, 4, bit, large) != signe;
        }
    std::printf("%d\\n", faux);
    return faux != 0;
}
""", encoding="utf-8")
    exe = tmp_path / toolchain.exe_name("bits")
    toolchain.check(toolchain.compile_exe([source], exe))
    assert toolchain.check([str(exe)]).stdout.strip() == "0"
