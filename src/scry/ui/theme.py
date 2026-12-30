"""Identite visuelle de l'IHM : couleurs, polices, espacements.

Tout ce qui se voit est regle ici. Fonds graphite, texte en Inter, code et valeurs
en JetBrains Mono. Deux couleurs ont un sens et ne servent a rien d'autre :

  * le violet designe : selection, case cochee, barre de defilement saisie ;
  * l'orange est du padding.

Les polices voyagent dans le paquet, avec leurs licences OFL (dossier fonts/).
"""

from pathlib import Path

from imgui_bundle import imgui

from scry import model
from scry.ui.tree import PADDING as PADDING_KIND

FONTS_DIR = Path(__file__).parent / "fonts"
TEXT_SIZE = 15.0
MONO_SIZE = 16.0


def rgba(code, alpha=1.0):
    """0xRRGGBB -> (r, g, b, a), de 0 a 1."""
    return ((code >> 16 & 0xFF) / 255.0, (code >> 8 & 0xFF) / 255.0, (code & 0xFF) / 255.0,
            alpha)


# Fonds, du plus sombre au plus clair, puis les traits et le texte.
BG = rgba(0x0E1116)
SURFACE = rgba(0x151A21)
RAISED = rgba(0x1B222B)
LINE = rgba(0x262E39)
LINE_STRONG = rgba(0x3A4554)
TEXT = rgba(0xE6EAF0)
MUTED = rgba(0x8B96A5)

ACCENT = rgba(0xB79CF7)
ACCENT_BG = rgba(0x2F2650)
PADDING = rgba(0xF2A93B)
ERROR = rgba(0xF06A6A)

# Couleur d'un membre selon sa nature.
KINDS = {
    model.FUNDAMENTAL: rgba(0xC3D3EC),
    model.ENUM: rgba(0x8ADFB4),
    model.POINTER: rgba(0xF09AA8),
    model.ARRAY: rgba(0x7CC4F5),
    model.STRUCT: TEXT,
    model.CLASS: TEXT,
    model.UNION: rgba(0xEDA6E4),
    model.BASE: rgba(0x9FB0C6),
    PADDING_KIND: PADDING,
}

COLORS = {
    "text": TEXT, "text_disabled": MUTED, "window_bg": BG, "child_bg": SURFACE,
    "popup_bg": RAISED, "border": LINE, "separator": LINE,
    "frame_bg": RAISED, "frame_bg_hovered": LINE, "frame_bg_active": LINE,
    "button": RAISED, "button_hovered": LINE, "button_active": LINE_STRONG,
    "header": ACCENT_BG, "header_hovered": LINE, "header_active": ACCENT_BG,
    "check_mark": ACCENT, "text_selected_bg": ACCENT[:3] + (0.30,), "nav_cursor": ACCENT,
    "scrollbar_bg": rgba(0, 0.0), "scrollbar_grab": LINE_STRONG,
    "scrollbar_grab_hovered": MUTED, "scrollbar_grab_active": ACCENT,
    "separator_hovered": LINE_STRONG, "separator_active": ACCENT,
    "table_header_bg": RAISED, "table_border_strong": LINE, "table_border_light": LINE,
    "table_row_bg": rgba(0, 0.0), "table_row_bg_alt": RAISED[:3] + (0.45,),
}

# Dimensions a l'echelle 100 % ; apply() les multiplie par celle de l'ecran.
METRICS = {
    "window_padding": (12, 10), "frame_padding": (9, 5), "cell_padding": (8, 4),
    "item_spacing": (9, 7), "item_inner_spacing": (7, 5), "indent_spacing": 18,
    "scrollbar_size": 12, "child_rounding": 10, "frame_rounding": 7, "popup_rounding": 8,
    "scrollbar_rounding": 6, "selectable_rounding": 5,
    "window_border_size": 0, "child_border_size": 1, "frame_border_size": 1,
    "popup_border_size": 1,
}

_fonts = {}


def setup():
    """Une fois par contexte ImGui : couleurs et polices, a l'echelle 100 %."""
    style, atlas = imgui.get_style(), imgui.get_io().fonts
    for name, color in COLORS.items():
        style.set_color_(getattr(imgui.Col_, name), color)
    for name, size in (("Inter-Regular", TEXT_SIZE), ("Inter-SemiBold", TEXT_SIZE),
                       ("JetBrainsMono-Regular", MONO_SIZE)):
        # La premiere chargee est celle par defaut.
        _fonts[name] = atlas.add_font_from_file_ttf(str(FONTS_DIR / (name + ".ttf")), size)
    apply_scale(1.0)


def apply_scale(scale):
    """Dimensions et police a l'echelle de l'ecran : 1,5 pour 150 %."""
    style = imgui.get_style()
    for name, value in METRICS.items():
        scaled = tuple(v * scale for v in value) if isinstance(value, tuple) else value * scale
        setattr(style, name, scaled)
    style.font_scale_dpi = scale


def push_mono():
    """Code et valeurs. A refermer par imgui.pop_font()."""
    imgui.push_font(_fonts["JetBrainsMono-Regular"], MONO_SIZE)


def title(text):
    imgui.push_font(_fonts["Inter-SemiBold"], TEXT_SIZE)
    imgui.text(text)
    imgui.pop_font()
