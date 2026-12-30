"""Scry - visualiseur d'introspection C++.

A partir d'un .h fourni par un tiers, sans y toucher : la structure complete
avec offsets, tailles et padding, un inspecteur par membre, et le code C++
capable de lire ces memes donnees en memoire.

La fenetre est entierement occupee par une vue racine redimensionnee a chaque
frame : barre d'outils, puis trois colonnes a separateurs deplacables
(structures, membres, inspecteur), puis une barre d'etat.

Lancement : scry ui
Sans interface graphique : scry --help
"""

import os
import traceback

import glfw
import OpenGL.GL as gl
from imgui_bundle import imgui
from imgui_bundle.python_backends.glfw_backend import GlfwRenderer

from scry.codegen import generator as codegen
from scry.config import load_config
from scry.parsing.introspect import IntrospectionError, Introspector
from scry.runtime import memory
from scry.ui import inspector, render, theme
from scry.ui import tree as tree_mod

MEMORY_NONE = "none"
MEMORY_DEMO = "demo"
MEMORY_SHM = "shm"


Window = imgui.WindowFlags_
Table = imgui.TableFlags_
Column = imgui.TableColumnFlags_

ROOT_FLAGS = (Window.no_decoration | Window.no_move | Window.no_saved_settings
              | Window.no_bring_to_front_on_focus | Window.no_scroll_with_mouse)
LAYOUT_FLAGS = Table.resizable | Table.no_pad_outer_x
LIST_FLAGS = Table.row_bg | Table.scroll_y | Table.sizing_stretch_prop


class AppState(object):
    """Tout l'etat mutable au meme endroit, plutot que disperse dans la boucle."""

    def __init__(self, cfg=None, header=None, include_types=None, exclude_types=None):
        self.cfg = cfg if cfg is not None else load_config()
        self.header = header
        # Filtre du modele : ce qui est parse. Les types ecartes ici ne sont
        # dans aucune vue, ni dans le C++ genere depuis l'IHM.
        self.include_types = include_types
        self.exclude_types = exclude_types
        # Filtre d'affichage : il ne retire rien du modele. Sa valeur de
        # depart vient de [ui] type_filter, pour retrouver son perimetre
        # habituel d'un lancement a l'autre.
        self.type_filter = self.cfg.get("ui", "type_filter", "")
        self.files = []          # headers effectivement parses
        self.structs = []
        self.paddings = []       # padding de chaque structure, calcule une fois
        self.problems = []       # rapport de parsing : echecs partiels, conflits
        self.error = ""          # erreur bloquante
        self.selected = 0        # index de la structure courante
        self.selection = None    # id du noeud selectionne dans l'arbre
        self.tree = None
        self.source = None
        self.memory = MEMORY_NONE
        self.filter = ""
        self.toggled = frozenset()   # noeuds ouverts ou fermes a la main
        self._rows = (None, None)
        self._root_facts = (None, None)
        self.last_generated = ""
        # Memoire partagee : canal ouvert, nom du segment, dernier incident.
        from scry.producer import segment_name
        self.shm_name = segment_name(self.cfg)
        self.shm = None
        self.shm_error = ""
        self.reload()

    # -- lecture ------------------------------------------------------------
    def headers_label(self):
        return ", ".join(os.path.basename(p) for p in self.files) or "aucun header"

    def visible_structs(self):
        """(index, structure) des structures affichees, filtre de la liste."""
        return tree_mod.filter_structs(self.structs, self.type_filter)

    @property
    def current(self):
        if 0 <= self.selected < len(self.structs):
            return self.structs[self.selected]
        return None

    @property
    def selected_node(self):
        if self.tree is None:
            return None
        return tree_mod.find(self.tree, self.selection) or self.tree

    def rows(self):
        """Lignes du tableau, recalculees seulement si l'arbre, le filtre ou un
        noeud ouvert change."""
        key = (self.tree, self.filter, self.toggled)
        if self._rows[0] != key:
            keep = tree_mod.filter_fields(self.tree, self.filter)
            self._rows = (key, tree_mod.visible_rows(self.tree, self.toggled, keep))
        return self._rows[1]

    def facts(self):
        """Contenu de l'inspecteur. Celui de la racine parcourt toute la structure et ne
        depend pas de la memoire : on le garde."""
        node = self.selected_node
        if node is None or not node.is_root:
            return inspector.facts(node, self.current, self.source, self.cfg.cpp_namespace)
        if self._root_facts[0] is not node:
            self._root_facts = (node, inspector.facts(node, self.current))
        return self._root_facts[1]

    # -- actions ------------------------------------------------------------
    def reload(self):
        previous = self.current.name if self.current is not None else None
        self.error, self.problems = "", []
        introspector = Introspector(self.cfg, include_types=self.include_types,
                                    exclude_types=self.exclude_types)
        try:
            self.structs = introspector.parse(self.header)
            self.files = list(introspector.report.parsed)
            # Echecs partiels et conflits d'ABI : le modele est la, mais
            # incomplet ou douteux, cela doit se voir.
            self.problems = introspector.report.lines()
            if not self.structs:
                self.error = ("Aucune structure de premier niveau dans %s"
                              % self.headers_label())
        except IntrospectionError as exc:
            self.structs, self.error = [], str(exc)
        except Exception as exc:  # castxml, MSVC, template : on affiche au lieu de crasher
            self.structs = []
            self.error = "%s\n%s" % (exc, traceback.format_exc(limit=3))
        self.paddings = [s.padding_bytes() for s in self.structs]
        names = [s.name for s in self.structs]
        self.selected = names.index(previous) if previous in names else 0
        self.selection = None
        self.rebuild()

    def select_struct(self, index):
        if index != self.selected:
            self.selected = index
            self.selection = None
            self.rebuild()

    def toggle(self, node_id):
        self.toggled = self.toggled ^ {node_id}

    def set_memory(self, mode):
        if mode == MEMORY_SHM and not self.connect_shm():
            return
        if mode != MEMORY_SHM:
            self.disconnect_shm()
        if mode != self.memory:
            self.memory = mode
            self.rebuild()

    def connect_shm(self):
        """Ouvre le canal et selectionne la structure qu'il annonce."""
        from scry.runtime import shm
        self.disconnect_shm()
        try:
            self.shm = shm.ShmChannelSource(self.shm_name)
        except (shm.ShmError, ValueError, OSError) as exc:
            self.shm_error = str(exc)
            return False
        self.shm_error = ""
        names = [s.name for s in self.structs]
        if self.shm.type_name in names:
            self.select_struct(names.index(self.shm.type_name))
        return True

    def disconnect_shm(self):
        if self.shm is not None:
            self.shm.close()
        self.shm = None

    def tick(self):
        """A chaque frame : nouvel instantane du canal."""
        if self.memory == MEMORY_SHM and self.shm is not None:
            if not self.shm.refresh() and self.shm.stale:
                # Producteur relance avec une autre structure : rouvrir, sinon
                # l'affichage resterait fige sur l'ancienne.
                self.connect_shm()
                self.rebuild()

    def shm_matches(self, struct):
        return (self.shm is not None and struct is not None
                and struct.size == self.shm.payload_size)

    def rebuild(self):
        current = self.current
        if current is None:
            self.tree, self.source = None, None
            return
        self.tree = tree_mod.build_tree(current)
        if tree_mod.find(self.tree, self.selection) is None:
            self.selection = self.tree.id
        if self.memory == MEMORY_DEMO:
            self.source = memory.BufferSource(memory.make_demo_buffer(current))
        elif self.memory == MEMORY_SHM and self.shm_matches(current):
            # Une autre structure que celle publiee n'a pas la meme taille, ou
            # pas le meme sens : on ne decode que si la taille correspond.
            self.source = self.shm
        else:
            self.source = None

    def generate(self):
        try:
            self.last_generated = codegen.generate(self.structs, self.cfg)
        except Exception as exc:
            self.error = "Génération impossible : %s" % exc


# ---------------------------------------------------------------------------
# Panneaux
# ---------------------------------------------------------------------------
def _toolbar(state):
    if imgui.button("Recharger"):
        state.reload()
    imgui.same_line()
    if imgui.button("Générer le C++"):
        state.generate()

    imgui.same_line()
    imgui.text_disabled("|")
    imgui.same_line()
    imgui.text("Mémoire")
    imgui.same_line()
    if imgui.radio_button("aucune", state.memory == MEMORY_NONE):
        state.set_memory(MEMORY_NONE)
    imgui.same_line()
    if imgui.radio_button("motif de démo", state.memory == MEMORY_DEMO):
        state.set_memory(MEMORY_DEMO)
    if imgui.is_item_hovered():
        imgui.set_tooltip("Buffer rempli par (i * 7 + 3) % 251, décodé via les offsets.\n"
                          "Le visualiseur C++ (scry viewer) lit exactement les mêmes "
                          "octets :\nles valeurs des deux IHM doivent coïncider.")
    imgui.same_line()
    if imgui.radio_button("mémoire partagée", state.memory == MEMORY_SHM):
        state.set_memory(MEMORY_SHM)
    if imgui.is_item_hovered():
        imgui.set_tooltip("Canal Scry publié par un processus C++ (scry producer, ou\n"
                          "scry::shm::Publisher dans l'application). Relu à chaque image.")
    imgui.same_line()
    em = imgui.get_font_size()
    imgui.set_next_item_width(9 * em)
    changed, name = imgui.input_text("##segment", state.shm_name)
    if changed:
        state.shm_name = name
        if state.memory == MEMORY_SHM:
            state.set_memory(MEMORY_NONE)
    if state.shm_error:
        imgui.same_line()
        imgui.text_colored(theme.ERROR, "!")
        imgui.set_item_tooltip(state.shm_error)

    imgui.same_line()
    imgui.text_disabled("|")
    imgui.same_line()
    imgui.text("Filtre")
    imgui.same_line()
    imgui.set_next_item_width(16 * em)
    _, state.filter = imgui.input_text_with_hint("##filtre", "nom ou type de membre", state.filter)

    cfg = state.cfg
    info = "%s    %s %s %s%s" % (state.headers_label(), cfg.compiler, cfg.arch, cfg.std,
                                 (" " + cfg.cl_flags) if cfg.cl_flags else "")
    imgui.same_line()
    x = (imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x
         - imgui.calc_text_size(info).x)
    if x > imgui.get_cursor_pos_x():
        imgui.set_cursor_pos_x(x)
    imgui.text_disabled(info)


def _problems(state):
    lines = ([state.error] if state.error else []) + list(state.problems)
    if not lines:
        return
    imgui.push_style_color(imgui.Col_.text, theme.ERROR)
    if imgui.collapsing_header("%d incident(s)" % len(lines), imgui.TreeNodeFlags_.default_open):
        for line in lines:
            imgui.text_wrapped(line)
    imgui.pop_style_color()


def _structs_panel(state):
    visibles = state.visible_structs()
    theme.title("Structures")
    imgui.same_line()
    if len(visibles) == len(state.structs):
        imgui.text_disabled("(%d)" % len(state.structs))
    else:
        imgui.text_disabled("(%d / %d)" % (len(visibles), len(state.structs)))
    # Le filtre peut masquer la structure choisie : on bascule alors sur la
    # premiere visible, sinon les autres panneaux montreraient un type absent
    # de la liste.
    indices = [i for i, _ in visibles]
    if indices and state.selected not in indices:
        state.select_struct(indices[0])
    imgui.set_next_item_width(-1)
    changed, state.type_filter = imgui.input_text_with_hint("##filtre_types", "texte ou app::*",
                                                            state.type_filter)
    if imgui.is_item_hovered():
        imgui.set_tooltip("Filtre d'affichage : texte, ou motif glob ('app::*').\n"
                          "Pour écarter des types du modèle lui-même, voir\n"
                          "[introspection] include_types et exclude_types, ou -t et -x.")
    if not imgui.begin_table("liste_structures", 3, LIST_FLAGS):
        return
    imgui.table_setup_scroll_freeze(0, 1)
    imgui.table_setup_column("Nom", Column.width_stretch, 1.0)
    em = imgui.get_font_size()
    imgui.table_setup_column("sizeof", Column.width_fixed, 4 * em)
    imgui.table_setup_column("pad", Column.width_fixed, 3 * em)
    imgui.table_headers_row()
    theme.push_mono()
    for index, s in visibles:
        imgui.table_next_row()
        imgui.table_next_column()
        name = s.name + ("  (v)" if s.is_polymorphic else "")
        clicked, _ = imgui.selectable("%s##s%d" % (name, index), index == state.selected,
                                      imgui.SelectableFlags_.span_all_columns)
        if clicked:
            state.select_struct(index)
        if imgui.is_item_hovered():
            imgui.set_tooltip("%s\n%s%s" % (s.name, s.header,
                                            "\n(v) : polymorphe, vptr à l'offset 0"
                                            if s.is_polymorphic else ""))
        imgui.table_next_column()
        imgui.text("-" if s.size is None else str(s.size))
        imgui.table_next_column()
        pad = state.paddings[index]
        if pad:
            imgui.text_colored(theme.PADDING, str(pad))
        else:
            imgui.text_disabled("0")
    imgui.pop_font()
    imgui.end_table()


def _members_panel(state):
    s = state.current
    if s is None or state.tree is None:
        imgui.text_disabled("Aucune structure.")
        return
    theme.title(s.name)
    imgui.same_line()
    imgui.text_disabled("sizeof %s   alignof %s   padding %s%s"
                        % (s.size, s.align, state.paddings[state.selected],
                           "   polymorphe" if s.is_polymorphic else ""))
    picked = render.render_memory_map(state.tree, state.selected_node)
    if picked:
        state.selection = picked
    picked, toggled = render.render_members(state.rows(), state.selection, state.source)
    if picked:
        state.selection = picked
    if toggled:
        state.toggle(toggled)


def _inspector_panel(state):
    theme.title("Inspecteur")
    imgui.begin_child("faits")
    node = state.selected_node
    inspector.render(state.facts(), node.label if node is not None else "")
    imgui.end_child()


def _status_bar(state):
    parts = ["%d structure(s)" % len(state.structs),
             "%d header(s)" % len(state.files)]
    if state.memory == MEMORY_DEMO:
        parts.append("mémoire : motif de démo")
    elif state.memory == MEMORY_SHM and state.shm is not None:
        if state.source is None:
            parts.append("mémoire : '%s' publie %s (%d o), pas cette structure"
                         % (state.shm_name, state.shm.type_name, state.shm.payload_size))
        else:
            parts.append("mémoire : '%s', publication %d"
                         % (state.shm_name, state.shm.publications))
    if state.last_generated:
        parts.append("généré : %s" % state.last_generated)
    imgui.text_disabled("   |   ".join(parts))


def _panel(name, content, state, reserve):
    """Une colonne : un cadre arrondi jusqu'a la barre d'etat."""
    if imgui.begin_child(name, (0, -reserve), imgui.ChildFlags_.borders):
        content(state)
    imgui.end_child()


def draw(state):
    state.tick()
    imgui.set_next_window_pos((0, 0))
    imgui.set_next_window_size(imgui.get_io().display_size)
    imgui.begin("Scry", None, ROOT_FLAGS)

    _toolbar(state)
    _problems(state)

    # Hauteur laissee sous les colonnes pour la barre d'etat.
    reserve = imgui.get_frame_height_with_spacing()
    if imgui.begin_table("layout", 3, LAYOUT_FLAGS):
        imgui.table_setup_column("Structures", Column.width_stretch, 0.22)
        imgui.table_setup_column("Membres", Column.width_stretch, 0.50)
        imgui.table_setup_column("Inspecteur", Column.width_stretch, 0.28)
        imgui.table_next_row()
        imgui.table_next_column()
        _panel("structures", _structs_panel, state, reserve)
        imgui.table_next_column()
        _panel("membres", _members_panel, state, reserve)
        imgui.table_next_column()
        _panel("inspecteur", _inspector_panel, state, reserve)
        imgui.end_table()

    _status_bar(state)
    imgui.end()


def _screen_scale(window):
    """Echelle a appliquer a l'IHM. Sous macOS, la fenetre se compte deja en points :
    seul reste ce que le framebuffer ne couvre pas."""
    pixels, points = glfw.get_framebuffer_size(window)[0], glfw.get_window_size(window)[0]
    return glfw.get_window_content_scale(window)[0] * (points / pixels if pixels else 1.0)


def main(cfg=None, header=None, include_types=None, exclude_types=None):
    state = AppState(cfg=cfg, header=header, include_types=include_types,
                     exclude_types=exclude_types)

    if not glfw.init():
        raise SystemExit("glfw.init a échoué")

    # La taille demandee suit l'echelle de l'ecran (150 % : fenetre 1,5 fois plus grande).
    glfw.window_hint(glfw.SCALE_TO_MONITOR, glfw.TRUE)
    # Le backend OpenGL d'imgui-bundle ecrit ses shaders en GLSL 330.
    glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
    glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
    glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
    glfw.window_hint(glfw.OPENGL_FORWARD_COMPAT, glfw.TRUE)
    window = glfw.create_window(1600, 900, "Scry - introspection C++", None, None)
    if not window:
        glfw.terminate()
        raise SystemExit("Création de la fenêtre impossible")

    glfw.make_context_current(window)
    glfw.swap_interval(1)
    imgui.create_context()
    impl = GlfwRenderer(window)
    theme.setup()
    scale = 1.0

    try:
        while not glfw.window_should_close(window):
            glfw.poll_events()
            impl.process_inputs()
            # L'ecran a pu changer : la fenetre glisse d'un ecran a 100 % vers un a 150 %.
            previous, scale = scale, _screen_scale(window)
            if scale != previous:
                theme.apply_scale(scale)
            imgui.new_frame()

            draw(state)

            gl.glClearColor(*theme.BG)
            gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            imgui.render()
            impl.render(imgui.get_draw_data())
            glfw.swap_buffers(window)
    finally:
        state.disconnect_shm()
        impl.shutdown()
        glfw.terminate()


if __name__ == "__main__":
    main()
