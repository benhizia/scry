"""IHM Python executee sans fenetre : contexte ImGui, frames, trois sources.

Aucun OpenGL : new_frame, draw, render, sans rendu des draw lists. Saute si
imgui-bundle (Python 3.11 au moins) ou castxml manque.
"""

import struct
import time
import uuid
from multiprocessing import shared_memory

import pytest

pytest.importorskip("imgui_bundle")
pytest.importorskip("glfw")
import toolchain  # noqa: E402

pytestmark = toolchain.needs_castxml

from imgui_bundle import imgui  # noqa: E402

from scry.config import load_config  # noqa: E402
from scry.runtime import shm  # noqa: E402

HEADER_H = "#pragma once\nnamespace demo { struct Etat { int mode; double vitesse; }; " \
           "struct Autre { char c; }; }\n"


@pytest.fixture
def ui(tmp_path):
    from scry.ui import app
    (tmp_path / "demo.h").write_text(HEADER_H, encoding="utf-8")
    segment = "scry_ui_%s" % uuid.uuid4().hex[:8]
    ini = tmp_path / "scry.ini"
    ini.write_text(toolchain.ini_paths(headers="demo.h")
                   + toolchain.ini_castxml()
                   + "[shm]\nname = %s\n" % segment, encoding="utf-8")
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = (1600, 900)
    io.set_ini_filename("")
    # Le moteur de rendu s'occupe des textures : ici, personne ne les envoie.
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    app.theme.setup()
    state = app.AppState(cfg=load_config(ini))
    yield app, state, segment
    state.disconnect_shm()
    imgui.destroy_context(ctx)


def _frames(app, state, n=3):
    for _ in range(n):
        imgui.new_frame()
        app.draw(state)
        imgui.render()


def test_frames_sans_memoire_et_en_demo(ui):
    app, state, _ = ui
    assert [s.name for s in state.structs] == ["demo::Autre", "demo::Etat"]
    _frames(app, state)
    state.set_memory(app.MEMORY_DEMO)
    _frames(app, state)
    assert state.source is not None


def test_memoire_partagee(ui):
    app, state, segment = ui
    state.set_memory(app.MEMORY_SHM)
    assert state.memory == app.MEMORY_NONE and "producteur" in state.shm_error
    _frames(app, state)

    payload = struct.pack("<i4xd", 7, 2.5)
    head = struct.pack("<IIIIQQ", shm.MAGIC, shm.VERSION, 128, len(payload), 2, 0)
    raw = head + b"demo::Etat".ljust(96, b"\0") + payload
    seg = shared_memory.SharedMemory(name=segment, create=True, size=len(raw))
    try:
        seg.buf[:len(raw)] = raw
        state.set_memory(app.MEMORY_SHM)
        # La structure annoncee par le segment est selectionnee.
        assert state.memory == app.MEMORY_SHM and state.current.name == "demo::Etat"
        _frames(app, state)
        from scry.runtime.memory import decode
        mode = state.current.fields[0]
        assert decode(state.source, mode) == "7"
        # Nouvelle publication : relue a la frame suivante.
        struct.pack_into("<i", seg.buf, 128, 9)
        struct.pack_into("<Q", seg.buf, 16, 4)
        _frames(app, state, 1)
        assert decode(state.source, mode) == "9"
        assert state.shm.publications == 2
        # Autre structure, autre taille : pas de decodage.
        state.select_struct(0)
        assert state.source is None
        _frames(app, state)
        state.set_memory(app.MEMORY_NONE)
        assert state.shm is None
    finally:
        state.disconnect_shm()
        seg.close()
        seg.unlink()


def test_filtre_des_types(ui):
    """Deux filtres distincts : celui de l'affichage, et celui du modele."""
    app, state, _ = ui
    noms = {s.name for s in state.structs}
    assert {"demo::Etat", "demo::Autre"} <= noms

    # Affichage : le modele garde tout, la liste se reduit.
    state.type_filter = "Autre"
    assert [s.name for _, s in state.visible_structs()] == ["demo::Autre"]
    state.type_filter = "demo::E*"                       # motif glob
    assert [s.name for _, s in state.visible_structs()] == ["demo::Etat"]
    _frames(app, state)                                  # l'IHM se dessine filtree
    # La structure choisie ne peut pas rester hors de la liste affichee.
    assert state.current.name == "demo::Etat"
    state.type_filter = ""
    assert len(state.visible_structs()) == len(state.structs)

    # Modele : le type ecarte n'existe plus nulle part.
    state.include_types = ["demo::Autre"]
    state.reload()
    assert [s.name for s in state.structs] == ["demo::Autre"]
    _frames(app, state)


def test_seules_les_lignes_visibles_sont_dessinees(ui, tmp_path, monkeypatch):
    """3 000 membres : le ListClipper ne decode et ne dessine que l'ecran."""
    app, state, _ = ui
    gros = tmp_path / "gros.h"
    gros.write_text("struct Gros {\n%s};\n" % "".join("float f%d;\n" % i for i in range(3000)),
                    encoding="utf-8")
    state.header = [str(gros)]
    state.reload()
    state.set_memory(app.MEMORY_DEMO)
    assert len(state.rows()) == 3001
    _frames(app, state)
    dessinees = []
    ligne = app.render._row
    monkeypatch.setattr(app.render, "_row",
                        lambda node, *a: dessinees.append(node.label) or ligne(node, *a))
    start = time.perf_counter()
    _frames(app, state, 1)
    assert 5 < len(dessinees) < 100
    assert time.perf_counter() - start < 1.0


def test_ouvrir_un_tableau_de_structures(ui, tmp_path):
    app, state, _ = ui
    header = tmp_path / "t.h"
    header.write_text("struct P { double a; int b; };\nstruct S { P p[3]; float f[4]; };\n",
                      encoding="utf-8")
    state.header = [str(header)]
    state.reload()
    state.select_struct([s.name for s in state.structs].index("S"))
    state.set_memory(app.MEMORY_DEMO)
    assert [n.label for n, _, _ in state.rows()] == ["S", "p[3]", "f[4]"]
    p = state.tree.children[0]
    state.toggle(p.id)
    state.toggle(p.children[2].id)
    assert [(n.label, n.offset) for n, _, _ in state.rows()] == [
        ("S", 0), ("p[3]", 0), ("[0]", 0), ("[1]", 16), ("[2]", 32),
        ("a", 32), ("b", 40), ("[padding 4 o]", 44), ("f[4]", 48)]
    state.selection = p.children[2].children[1].id
    assert dict(state.facts())["offsetof"] == "offsetof(S, p[2].b)"
    _frames(app, state)
    state.toggle(p.id)
    assert len(state.rows()) == 3


def test_theme_a_l_echelle_de_l_ecran(ui):
    app, state, _ = ui
    theme = app.theme
    for scale in (1.5, 1.0, 2.0):           # sans derive d'un ecran a l'autre
        theme.apply_scale(scale)
        _frames(app, state)
        style = imgui.get_style()
        assert (style.indent_spacing, style.font_scale_dpi) == (18 * scale, scale)
    # Chaque police a sa licence a cote d'elle.
    familles = {p.name.split("-")[0] for p in theme.FONTS_DIR.glob("*.ttf")}
    assert familles == {"Inter", "JetBrainsMono"}
    assert all((theme.FONTS_DIR / (f + "-OFL.txt")).is_file() for f in familles)


def test_clic_sur_la_fleche_et_sur_la_ligne(ui, tmp_path, monkeypatch):
    """Une vraie souris : la fleche ouvre, le reste de la ligne selectionne."""
    app, state, _ = ui
    header = tmp_path / "t.h"
    header.write_text("struct S { int n; float f[4]; };\n", encoding="utf-8")
    state.header = [str(header)]
    state.reload()
    positions = {}
    ligne = app.render._row

    def espion(node, depth, *a):
        out = ligne(node, depth, *a)
        positions[node.label] = (depth, imgui.get_item_rect_min().y)
        return out
    monkeypatch.setattr(app.render, "_row", espion)
    colonne = {}
    arbre = imgui.tree_node_ex
    monkeypatch.setattr(app.render.imgui, "tree_node_ex", lambda *a: (
        colonne.__setitem__(a[2], imgui.get_cursor_screen_pos().x), arbre(*a))[1])
    _frames(app, state)

    def clic(x, y):
        io = imgui.get_io()
        for down in (None, True, False):
            io.add_mouse_pos_event(x, y)
            if down is not None:
                io.add_mouse_button_event(0, down)
            _frames(app, state, 1)
        _frames(app, state, 1)

    y = positions["f[4]"][1] + 5
    clic(colonne["f[4]"] + 8, y)
    assert [n.label for n, _, _ in state.rows()] == ["S", "n", "f[4]", "[0]", "[1]", "[2]", "[3]"]
    assert state.selected_node.is_root
    clic(colonne["f[4]"] + 200, y)               # loin de la fleche, dans une autre colonne
    assert state.selected_node.label == "f[4]"
    clic(colonne["f[4]"] + 8, y)
    assert len(state.rows()) == 3
