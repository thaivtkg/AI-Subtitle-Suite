"""Single source of truth for the UI: Obsidian Pro DAW design system.

Neutral charcoal surfaces (#0C0D10 -> #14161B -> #1C1F26 -> #262A34) preserve
video color fidelity, paired with crisp 1px borders, Indigo primary CTA (#5B5BF0),
Sky Cyan focus/waveform accent (#38BDF8), high-contrast neutral typography, and
tabular monospace timecodes.
`ui.theme.Theme` aliases these values for backward compatibility.
"""


class ColorToken:
    # Surfaces (Obsidian Pro DAW — Neutral Charcoal)
    BG_APP = "#0C0D10"           # Deep Neutral Charcoal (Main backdrop)
    SURFACE = "#14161B"          # Charcoal Surface (Panels, Sidebars, Table container)
    SURFACE_ELEVATED = "#1C1F26" # Elevated Surface (Inputs, ComboBox, SpinBox, Cards)
    SURFACE_SOFT = "#262A34"     # Hover control, Chip, Secondary toolbar buttons
    BORDER = "#232732"           # Primary 1px panel/region border
    BORDER_MUTED = "#343A49"     # Stronger 1px border for interactive controls & dividers

    # Primary & Accent (Indigo CTA + Sky Cyan DAW Accent)
    PRIMARY = "#5B5BF0"          # Indigo Primary CTA (Generate, Save, Export)
    PRIMARY_HOVER = "#6E6EF5"    # Primary hover state
    PRIMARY_PRESSED = "#4B4BD8"  # Primary pressed state
    PRIMARY_PINK = "#5B5BF0"     # Deprecated alias to Primary
    PRIMARY_GREEN = "#10B981"    # Emerald 500 (Status only)
    PRIMARY_GRADIENT = "#5B5BF0" # Single-hue solid primary
    ACCENT = "#38BDF8"           # Sky Cyan (Waveform, Focus ring, Active tab indicator)
    ACCENT_HOVER = "#7DD3FC"     # Lighter Sky Cyan hover

    # Semantic Status
    SUCCESS = "#10B981"          # Complete / Valid / Clean
    DANGER = "#EF4444"           # Playhead / Delete / Error
    WARNING = "#F59E0B"          # Overlap / Gap / High CPS
    INFO = "#38BDF8"             # Informational accent

    # Text hierarchy (High-contrast neutral typography)
    TEXT_PRIMARY = "#F3F5F8"     # Subtitle content & headings (17.5:1 on BG_APP)
    TEXT_SECONDARY = "#9CA3B2"   # Labels, metadata (7.3:1 on BG_APP)
    TEXT_MUTED = "#6E7687"       # Hints, placeholders (4.6:1 on BG_APP)
    TEXT_DISABLED = "#4B5262"    # Disabled text

    # Interaction overlays
    GLASS_SURFACE = "rgba(20, 22, 27, 0.92)"
    GLASS_EDGE = "rgba(255, 255, 255, 0.06)"
    GLASS_EDGE_TOP = "rgba(255, 255, 255, 0.10)"
    HOVER_OVERLAY = "rgba(255, 255, 255, 0.05)"
    SELECTED_SURFACE = "rgba(56, 189, 248, 0.14)"


class RadiusToken:
    INNER = 4      # Checkbox, radio, scrollbar handle, mini badges, segment tags
    CONTROL = 8    # Input, combo, buttons, tabs, list items
    SURFACE = 12   # Content surfaces, cards, dialogs, popovers
    FLOATING = 12  # Floating overlays, drawers
    PILL = 8       # Primary actions standardize to 8px control radius


class SpacingToken:
    XS = 4
    SM = 8    # Control-to-control, icon-to-text
    MD = 12   # Dense Studio 8/10 section rhythm
    LG = 16
    XL = 24


class SizeToken:
    CONTROL_HEIGHT = 32
    ICON_BUTTON = 36        # Standard icon-only button
    SIDEBAR_WIDTH = 64
    TOPBAR_HEIGHT = 42


class TypographyToken:
    FONT_FAMILY = '"Segoe UI Variable Text", "Segoe UI", "Inter", -apple-system, BlinkMacSystemFont, Roboto, Arial, sans-serif'
    FONT_DISPLAY = '"Segoe UI Variable Display", "Segoe UI", "Inter", sans-serif'
    FONT_MONO = '"Cascadia Mono", "JetBrains Mono", "Consolas", monospace'
    CAPTION = 11
    MONO = 12
    BODY = 13
    SECTION_TITLE = 13   # Semi-bold, title case
    PAGE_TITLE = 20
