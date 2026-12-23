"""scry raven : descripteur .rvndesc et glue de publication."""
import os

import pytest

import toolchain
from scry.codegen import raven

pytestmark = toolchain.needs_castxml

HEADER = os.path.join(os.path.dirname(__file__), "fixtures", "raven", "game_state.h")


def _cfg(directory):
    """Config du poste (castxml et compilateur vus par toolchain), pas le scry.ini du
    depot : sous Linux, sans [castxml] compiler, Scry supposerait MSVC."""
    from scry.config import load_config
    ini = directory / "scry.ini"
    ini.write_text(toolchain.ini_paths() + toolchain.ini_castxml(), encoding="utf-8")
    return load_config(str(ini))


@pytest.fixture(scope="module")
def variables(tmp_path_factory):
    from scry.parsing.introspect import Introspector
    it = Introspector(_cfg(tmp_path_factory.mktemp("cfg")))
    it.parse([HEADER])
    return it.variables


def test_descripteur(variables):
    text, placed, frame_size, schema = raven.build(
        raven.select_channels(variables, ["g_player", "g_render"]))
    lines = text.splitlines()
    assert lines[0] == "rvndesc 1"
    assert lines[1] == "schema 0x%016X" % schema
    assert "frame_size 72" in lines
    assert "item 1 Running" in lines
    assert "channel 1 56 12 3 g_render" in lines
    assert "field 4 1 float 24 4 1 -1 m pos.z" in lines      # unite relue du commentaire
    assert "field 7 -1 float 36 4 4 -1 hp health" in lines   # tableau de scalaires
    assert lines[-1] == "end"
    assert [off for _, off in placed] == [0, 56]


def test_canal_inconnu(variables):
    with pytest.raises(ValueError):
        raven.select_channels(variables, ["g_absent"])


def test_glue(variables, tmp_path):
    written = raven.generate(variables, ["g_render"], str(tmp_path), "t", [HEADER])
    glue = open(written[1]).read()
    assert "static_assert(sizeof(g_render) == 12" in glue
    assert "offsetof(decltype(g_render), level) == 8" in glue
    assert "std::memcpy(f + 0, &g_render, sizeof(g_render));" in glue


def test_struct_comme_canal(tmp_path):
    """Mode reseau : un canal par struct (message), sans glue de publication."""
    from scry.parsing.introspect import Introspector
    header = os.path.join(os.path.dirname(__file__), "fixtures", "raven", "net",
                          "03_multicast", "shared.hpp")
    it = Introspector(_cfg(tmp_path))
    structs = it.parse([header])
    written = raven.generate(it.variables, [], str(tmp_path), "t", [header],
                             structs=structs, type_names=["TelemetryBroadcast"])
    assert len(written) == 1                                  # descripteur seul
    text = open(written[0]).read()
    assert "channel 0 0 48 13 TelemetryBroadcast" in text     # 48, et non 44
    assert "field 1 -1 uint 8 8 1 -1 - sequence" in text
    with pytest.raises(ValueError):
        raven.select_types(structs, ["Absent"])


def test_tableau_de_structures_expanse(tmp_path):
    """Chaque element d'un tableau de structures est un champ a part entiere.

    Sans cela, le descripteur ne decrirait que steps[0] : les trois autres
    elements n'existeraient nulle part, et ne seraient donc ni enregistrables,
    ni observables, ni tracables.
    """
    from scry.parsing.introspect import Introspector
    header = os.path.join(os.path.dirname(__file__), "fixtures", "raven", "net",
                          "06_complex_structs", "shared.hpp")
    it = Introspector(_cfg(tmp_path))
    structs = it.parse([header])
    written = raven.generate(it.variables, [], str(tmp_path), "t", [header],
                             structs=structs, type_names=["ComplexCommand"])
    text = open(written[0]).read()

    # Le conteneur garde sa taille totale, et porte les quatre elements.
    assert "struct 32 64 1 -1 - steps" in text
    for i, offset in enumerate((32, 48, 64, 80)):
        assert "struct %d 16 1 -1 - steps[%d]" % (offset, i) in text
        # Les membres de chaque element sont a leur offset reel : c'est le
        # decalage de base qui les suit, pas une arithmetique du relecteur.
        assert "int %d 4 1 -1 - steps[%d].height_cm" % (offset + 4, i) in text
        # MovePhase est sur un uint8_t : non signee, meme si aucune valeur ne le montre.
        assert "uint %d 1 1 0 - steps[%d].phase" % (offset, i) in text
    assert "steps[4]" not in text                  # ni un cinquieme
    assert "steps.[]" not in text                  # ni l'ancienne forme

    # Un tableau de scalaires n'est pas expanse : il porte deja son count.
    assert "float 96 8 3 -1 - gains" in text


def test_champs_de_bits(tmp_path):
    """Un champ de bits devient sa nature, son unite de stockage et une ligne 'bits'."""
    from scry.parsing.introspect import Introspector
    header = tmp_path / "bits.hpp"
    header.write_text(
        "#include <cstdint>\n"
        "enum class Mode : uint8_t { Off, On, Auto };\n"
        "struct Etat {\n"
        "    uint32_t seq;\n"
        "    uint32_t mode : 3;\n"
        "    int32_t delta : 5;\n"
        "    uint32_t flag : 1;\n"
        "    uint32_t rest : 23;\n"
        "    uint16_t a : 4;\n"
        "    uint16_t b : 12;\n"
        "};\n")
    it = Introspector(_cfg(tmp_path))
    structs = it.parse([str(header)])
    written = raven.generate(it.variables, [], str(tmp_path), "t", [str(header)],
                             structs=structs, type_names=["Etat"])
    lines = open(written[0]).read().splitlines()

    def after(path):
        i = next(k for k, line in enumerate(lines) if line.endswith(" " + path))
        return lines[i], lines[i + 1]

    # 7 champs, sans les lignes bits
    assert any(line.startswith("channel 0 0 12 7 Etat") for line in lines)
    assert after("mode") == ("field 1 -1 uint 4 4 1 -1 - mode", "bits 0 3")
    assert after("delta") == ("field 2 -1 int 4 4 1 -1 - delta", "bits 3 5")
    assert after("flag") == ("field 3 -1 uint 4 4 1 -1 - flag", "bits 8 1")
    assert after("rest") == ("field 4 -1 uint 4 4 1 -1 - rest", "bits 9 23")
    assert after("a") == ("field 5 -1 uint 8 2 1 -1 - a", "bits 0 4")
    assert after("b") == ("field 6 -1 uint 8 2 1 -1 - b", "bits 4 12")

def test_endianness(variables):
    canaux = raven.select_channels(variables, ["g_player"])
    little, _, _, s_little = raven.build(canaux)
    big, _, _, s_big = raven.build(canaux, "big")
    assert "endian" not in little                       # defaut : rien d'ecrit (PC)
    assert big.splitlines()[2] == "endian big"          # avant frame_size
    assert big.replace("endian big\n", "").split("\n", 2)[2] == little.split("\n", 2)[2]
    assert s_big != s_little                            # l'empreinte change avec l'ordre
    with pytest.raises(ValueError):
        raven.build(canaux, "milieu")
