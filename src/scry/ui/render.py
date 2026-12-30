"""Rendu ImGui des membres : carte memoire et tree-table.

Une seule table, l'arbre dans la premiere colonne : chaque noeud occupe
exactement une ligne, l'arbre et les colonnes ne peuvent donc pas se decaler.
L'arbre arrive deja a plat (tree.visible_rows) : un ListClipper ne dessine que
les lignes a l'ecran, une structure de 3 000 membres coute autant qu'une petite.

Les trous de padding sont des lignes a part entiere, a leur offset : on voit
ou ils sont, pas seulement combien il y en a.
"""

from imgui_bundle import imgui

from scry import model
from scry.parsing.comments import without_banners
from scry.runtime.memory import decode
from scry.ui import tree as tree_mod

KIND_COLORS = {
    model.FUNDAMENTAL: (0.75, 0.85, 1.00, 1.0),
    model.ENUM: (0.95, 0.80, 0.50, 1.0),
    model.POINTER: (0.90, 0.60, 0.60, 1.0),
    model.ARRAY: (0.70, 0.90, 0.70, 1.0),
    model.STRUCT: (0.85, 0.85, 0.85, 1.0),
    model.UNION: (0.95, 0.70, 0.95, 1.0),
    model.CLASS: (0.85, 0.85, 0.85, 1.0),
    model.BASE: (0.65, 0.80, 0.90, 1.0),
    tree_mod.PADDING: (0.95, 0.60, 0.25, 0.85),
}
DEFAULT_COLOR = (0.85, 0.85, 0.85, 1.0)
NOTE_COLOR = (0.55, 0.55, 0.60, 1.0)

Table = imgui.TableFlags_
Column = imgui.TableColumnFlags_
Node = imgui.TreeNodeFlags_

MEMBER_TABLE_FLAGS = (Table.borders_inner_v | Table.row_bg | Table.resizable
                      | Table.scroll_y | Table.sizing_stretch_prop)
# no_tree_push_on_open : l'arbre est a plat, le retrait est pose a la main.
TREE_BRANCH = (Node.span_all_columns | Node.no_tree_push_on_open | Node.open_on_arrow
               | Node.open_on_double_click)
TREE_LEAF = Node.span_all_columns | Node.no_tree_push_on_open | Node.leaf


def color_of(node):
    return KIND_COLORS.get(node.kind, DEFAULT_COLOR)


# ---------------------------------------------------------------------------
# Tree-table
# ---------------------------------------------------------------------------
def render_members(rows, selection, source=None, height=0.0):
    """Tree-table des lignes de tree.visible_rows.

    Retourne (id du noeud clique, id du noeud ouvert ou ferme), None sinon.
    height suit la convention ImGui : 0 remplit la hauteur restante, une
    valeur negative la remplit moins cette marge.
    """
    if not imgui.begin_table("membres", 5, MEMBER_TABLE_FLAGS, (0.0, height)):
        return None, None
    em = imgui.get_font_size()          # les largeurs suivent la police, donc l'ecran
    imgui.table_setup_scroll_freeze(0, 1)
    imgui.table_setup_column("Nom", Column.width_stretch, 3.0)
    imgui.table_setup_column("Type", Column.width_stretch, 2.0)
    imgui.table_setup_column("Offset", Column.width_fixed, 4.5 * em)
    imgui.table_setup_column("Taille", Column.width_fixed, 4.5 * em)
    imgui.table_setup_column("Valeur", Column.width_stretch, 2.0)
    imgui.table_headers_row()

    picked = toggled = None
    clipper = imgui.ListClipper()
    clipper.begin(len(rows))
    while clipper.step():
        for node, depth, opened in rows[clipper.display_start:clipper.display_end]:
            clicked, switched = _row(node, depth, opened, node.id == selection, source)
            picked = node.id if clicked else picked
            toggled = node.id if switched else toggled
    imgui.end_table()
    return picked, toggled


def _row(node, depth, opened, selected, source):
    """Une ligne. Retourne (cliquee, ouverte ou fermee)."""
    imgui.table_next_row()
    imgui.table_next_column()
    imgui.push_id(node.id)

    flags = TREE_BRANCH if node.has_children else TREE_LEAF
    if selected:
        flags |= Node.selected
    imgui.set_next_item_open(opened)
    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + depth * imgui.get_style().indent_spacing)
    imgui.push_style_color(imgui.Col_.text, color_of(node))
    imgui.tree_node_ex("noeud", flags, node.label)
    imgui.pop_style_color()
    switched = imgui.is_item_toggled_open()
    clicked = imgui.is_item_clicked() and not switched
    if imgui.is_item_hovered():
        _tooltip(node)

    imgui.table_next_column()
    imgui.text(node.type_name)
    if node.note:
        imgui.same_line()
        imgui.text_colored(NOTE_COLOR, "[%s]" % node.note)

    imgui.table_next_column()
    if node.offset is not None:
        imgui.text(str(node.offset))

    imgui.table_next_column()
    if node.size is not None:
        imgui.text("%d o" % node.size)

    imgui.table_next_column()
    if source is not None and node.field is not None:
        imgui.text(_one_line(decode(source, node.field) or ""))
    imgui.pop_id()
    return clicked, switched


def _one_line(text):
    """Un char[] peut contenir n'importe quoi, et le clipper veut des lignes de meme hauteur."""
    return "".join(c if c.isprintable() else "." for c in text)


def _tooltip(node):
    lines = []
    if node.field is not None and node.field.access_path:
        lines.append(node.field.access_path)
    if node.offset is not None:
        lines.append("offset 0x%X" % node.offset)
    doc = without_banners(node.field.doc) if node.field is not None else ""
    if doc:
        lines += ["", doc]
    if lines:
        imgui.set_tooltip("\n".join(lines))


# ---------------------------------------------------------------------------
# Carte memoire
# ---------------------------------------------------------------------------
def _u32(rgb, alpha=1.0, factor=1.0):
    r, g, b = rgb[:3]
    return imgui.get_color_u32((r * factor, g * factor, b * factor, alpha))


def render_memory_map(root, selected=None):
    """Barre de sizeof octets : un segment par membre de premier niveau,
    padding hachure en orange, plage du noeud selectionne encadree.
    Retourne l'id du segment clique, ou None."""
    total = root.size
    if not total:
        return None

    em = imgui.get_font_size()
    height = 1.8 * em
    width = max(imgui.get_content_region_avail().x, 50.0)
    x0, y0 = imgui.get_cursor_screen_pos()
    imgui.invisible_button("carte_memoire", (width, height))
    hovered = imgui.is_item_hovered()
    clicked = imgui.is_item_clicked()
    mouse_x = imgui.get_mouse_pos().x

    draw = imgui.get_window_draw_list()
    scale = width / float(total)
    y1 = y0 + height
    under_mouse = None
    drawn_to = x0

    for index, (start, end, node) in enumerate(tree_mod.top_level_segments(root)):
        a = x0 + start * scale
        b = max(x0 + end * scale, a + 1.0)
        if hovered and under_mouse is None and a <= mouse_x < b:
            under_mouse = node
        if b < drawn_to + 1.0:
            continue                    # moins d'un pixel : deja couvert par le precedent
        drawn_to = b
        if node.is_padding:
            _hatched(draw, a, b, y0, y1)
        else:
            # Deux teintes alternees pour distinguer des membres voisins.
            factor = 0.55 if index % 2 else 0.42
            draw.add_rect_filled((a, y0), (b, y1), _u32(color_of(node), 1.0, factor))
        draw.add_line((a, y0), (a, y1), _u32((0.08, 0.08, 0.10)))

    draw.add_rect((x0, y0), (x0 + width, y1), _u32((0.5, 0.5, 0.55)))

    white, muted = _u32((1.0, 1.0, 1.0)), _u32(NOTE_COLOR)
    if selected is not None and selected.offset is not None and selected.size:
        a = x0 + selected.offset * scale
        b = max(x0 + (selected.offset + selected.size) * scale, a + 2.0)
        draw.add_rect((a - 1, y0 - 2), (b + 1, y1 + 2), white, thickness=2.0)

    if under_mouse is not None:
        imgui.set_tooltip("%s\n@%d  %d o" % (under_mouse.label, under_mouse.offset,
                                             under_mouse.size))

    # Graduations dessinees directement : un same_line positionne dans une
    # cellule de table depend de l'origine de la colonne et se perd.
    y_text = y1 + 0.2 * em
    draw.add_text((x0, y_text), muted, "0")
    end_label = "%d o" % total
    end_width = imgui.calc_text_size(end_label).x
    draw.add_text((x0 + width - end_width, y_text), muted, end_label)
    if selected is not None and selected.offset and selected.size:
        mark = "@%d" % selected.offset
        room = end_width + imgui.calc_text_size(mark).x + em
        mark_x = min(max(x0 + selected.offset * scale, x0 + 1.5 * em), x0 + width - room)
        draw.add_text((mark_x, y_text), white, mark)
    imgui.dummy((width, 1.4 * em))

    return under_mouse.id if clicked and under_mouse is not None else None


def _hatched(draw, a, b, y0, y1):
    """Un trou de padding : fond pale et hachures obliques."""
    color = KIND_COLORS[tree_mod.PADDING]
    height = y1 - y0
    draw.add_rect_filled((a, y0), (b, y1), _u32(color, 0.25))
    draw.push_clip_rect((a, y0), (b, y1), True)
    x = a - height
    while x < b:
        draw.add_line((x, y1), (x + height, y0), _u32(color, 0.9))
        x += height / 4
    draw.pop_clip_rect()
