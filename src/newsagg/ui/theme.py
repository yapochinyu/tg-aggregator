"""MODULE_CONTRACT: ui/theme.py
PURPOSE: the one place for interface styling - Quasar palette and CSS of the neo-brutalism theme (DESIGN §3).
LINKS: DESIGN §3, docs/design/references, ui.layout.build_layout (calls apply_theme for every page), ui.components
KEYWORDS: theme, neo-brutalism, palette, CSS variables --na-*, classes na-*, border, hard shadow, Quasar colors
INVARIANTS: colour values are defined only here; components and tabs use the na-* classes, --na-* variables and
    palette names (primary, ...). Not all sizes are here: layout.py sets frame widths (READING_WIDTH,
    TABLE_WIDTH), components.py and feed.py/originals.py set inline min-width styles, tabs use w-* classes.
    The style tokens are --na-border (frame), --na-shadow (offset shadow, no blur), --na-radius and
    --na-display (heading font); frames, buttons (primary, outline, unelevated), toggles, checkboxes, dialogs,
    table footers, tabs, chips and headings use them. Flat and round icon buttons get no frame and no shadow.
    Quasar's default outline frame (:before pseudo-element) is removed so that one black frame remains.
RATIONALE: the reading text (.na-body, .na-original) keeps a normal weight and line height on purpose -
    the style lives in frames and controls, the news stay calm to read (user's decision, task T-018).
    Fonts are system ones: nothing is downloaded.
"""

from __future__ import annotations

from nicegui import ui

# Quasar colours (buttons, toggles, indicators)
PALETTE = {
    "primary": "#FF3333",  # red - the main accent
    "secondary": "#0057FF",  # blue
    "accent": "#FFE500",  # yellow
    "positive": "#00A651",
    "negative": "#FF3333",
    "warning": "#FFB300",
    "info": "#000000",
    "dark": "#000000",
}

# RATIONALE: CSS is written one rule per line; E501 is turned off for this file in pyproject.toml, keep the format.
CSS = """
:root {
  --na-ink: #000000;
  --na-bg: #FFFFFF;
  --na-surface: #FFFFFF;
  --na-surface-2: #F3F3F0;
  --na-line: #000000;
  --na-text: #111111;
  --na-muted: #5A5A5A;
  --na-accent: #FF3333;
  --na-accent-soft: #FFE500;
  --na-yellow: #FFE500;
  --na-blue: #0057FF;
  --na-green: #00A651;
  --na-border: 2px solid var(--na-ink);
  --na-shadow: 4px 4px 0 0 var(--na-ink);
  --na-shadow-sm: 2px 2px 0 0 var(--na-ink);
  --na-radius: 0px;
  --na-display: "Segoe UI Variable Display", "Bahnschrift", "Arial Black", "Segoe UI", system-ui, sans-serif;
  --na-sans: "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, sans-serif;
}
body {
  background: var(--na-bg);
  color: var(--na-text);
  font-family: var(--na-sans);
  font-size: 15px;
  line-height: 1.55;
}
::selection { background: var(--na-yellow); color: var(--na-ink); }
a { color: var(--na-accent); text-decoration: none; font-weight: 600; }
a:hover { text-decoration: underline; text-decoration-thickness: 2px; }

/* Шапка и вкладки */
.q-header.na-header {
  background: var(--na-surface);
  color: var(--na-text);
  border-bottom: var(--na-border);
  box-shadow: none;
}
.na-brand { font-family: var(--na-display); font-size: 1.35rem; font-weight: 800; letter-spacing: -0.02em; text-transform: uppercase; }
.na-status { display: inline-flex; align-items: center; gap: 6px; font-size: 0.82rem; font-weight: 600; color: var(--na-text); }
.na-dot { width: 10px; height: 10px; border-radius: var(--na-radius); border: 1.5px solid var(--na-ink); background: var(--na-surface-2); }
.na-dot--ok { background: var(--na-green); }
.na-dot--bad { background: var(--na-accent); }
.na-tabs { border-bottom: var(--na-border); }
.na-tabs .q-tab { text-transform: none; font-family: var(--na-display); font-weight: 700; font-size: 0.95rem; color: var(--na-text); min-height: 44px; margin: 6px 3px; padding: 0 14px; border: 2px solid transparent; border-radius: var(--na-radius); }
.na-tabs .q-tab:hover { border-color: var(--na-ink); }
.na-tabs .q-tab--active { color: var(--na-ink); background: var(--na-yellow); border: var(--na-border); box-shadow: var(--na-shadow-sm); }
.na-tabs .q-tab__indicator { display: none; }
.na-tabs .q-tab .q-focus-helper { display: none; }
.q-tab-panels, .q-tab-panel { background: transparent; }
.q-tab-panel { padding: 24px 4px 48px; }

/* Кнопки и поля */
.q-btn { text-transform: none; font-weight: 700; letter-spacing: 0; border-radius: var(--na-radius); }
.q-btn.na-primary { border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow); padding: 4px 16px; font-family: var(--na-display); font-weight: 800; }
.q-btn.na-primary:hover { transform: translate(-1px, -1px); }
.q-btn.na-primary:active { transform: translate(3px, 3px); box-shadow: none; }
.q-btn--outline:before { border: none; }
.q-btn--outline, .q-btn--unelevated { border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow-sm); font-weight: 700; }
.q-btn--outline:active, .q-btn--unelevated:active { transform: translate(2px, 2px); box-shadow: none; }
.q-btn--round { box-shadow: none; }
.q-field--outlined .q-field__control { border-radius: var(--na-radius); background: var(--na-surface); }
.q-field--outlined .q-field__control:before { border: var(--na-border); border-radius: var(--na-radius); }
.q-field--outlined .q-field__control:hover:before { border-color: var(--na-ink); }
.q-field--outlined .q-field__control:after { border-radius: var(--na-radius); }
.q-field--outlined .q-field__label { color: var(--na-muted); font-weight: 600; }
.q-btn-toggle { border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow-sm); overflow: hidden; }
.q-btn-toggle .q-btn { background: var(--na-surface); color: var(--na-text); font-size: 0.85rem; padding: 4px 12px; border-radius: 0; }
.q-btn-toggle .q-btn + .q-btn { border-left: var(--na-border); }
.q-btn-toggle .q-btn { box-shadow: none; border: none; }
.q-btn-toggle .q-btn:active { transform: none; }
.q-btn-toggle .q-btn.bg-primary { background: var(--na-ink) !important; color: var(--na-surface) !important; }
.q-menu { border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow); }
.q-dialog .q-card { border: var(--na-border); box-shadow: var(--na-shadow); border-radius: var(--na-radius); }
.q-chip { border: 1.5px solid var(--na-ink); border-radius: var(--na-radius); background: var(--na-yellow); color: var(--na-ink); font-weight: 600; }
.q-tooltip { background: var(--na-ink); color: var(--na-surface); border-radius: var(--na-radius); font-size: 0.8rem; }
.q-notification { border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow); }

/* Карточка страницы */
.na-card {
  background: var(--na-surface);
  border: var(--na-border);
  border-radius: var(--na-radius);
  padding: 20px 22px 14px;
  box-shadow: var(--na-shadow);
}
.na-title { font-family: var(--na-display); font-size: 1.3rem; line-height: 1.25; font-weight: 800; letter-spacing: -0.01em; color: var(--na-ink); }
.na-score {
  flex: none; width: 44px; height: 44px; border: var(--na-border); border-radius: var(--na-radius);
  display: flex; align-items: center; justify-content: center;
  font-family: var(--na-display); font-weight: 800; font-size: 1.2rem; font-variant-numeric: tabular-nums;
}
.na-score--top { background: var(--na-accent); color: #FFFFFF; box-shadow: var(--na-shadow-sm); }
.na-score--high { background: var(--na-yellow); color: var(--na-ink); box-shadow: var(--na-shadow-sm); }
.na-score--mid { background: var(--na-surface); color: var(--na-ink); }
.na-score--low { border: 2px dashed #9A9A9A; color: #7A7A7A; }
.na-chip {
  display: inline-flex; align-items: center; padding: 0 8px; border-radius: var(--na-radius);
  font-size: 0.76rem; line-height: 1.7; font-weight: 600; color: var(--na-ink);
  background: var(--na-surface); border: 1.5px solid var(--na-ink);
}
.na-chip--tag { cursor: pointer; }
.na-chip--tag:hover { background: var(--na-yellow); }
.na-chip--plain { background: var(--na-ink); color: var(--na-surface); }
.na-chip--accent { background: var(--na-accent); color: #FFFFFF; }
.na-chip--sage { background: var(--na-blue); color: #FFFFFF; }
.na-level { background: var(--na-ink); color: #FFFFFF; }
.na-level--intern { background: var(--na-blue); color: #FFFFFF; }
.na-level--junior { background: var(--na-green); color: #FFFFFF; }
.na-level--middle { background: var(--na-accent); color: #FFFFFF; }
.na-level--senior { background: var(--na-yellow); color: var(--na-ink); }
.na-reason { color: var(--na-muted); font-size: 0.88rem; font-style: italic; }
.na-body { font-weight: 400; color: var(--na-text); }
.na-body p { margin: 0 0 0.6em; }
.na-body p:last-child { margin-bottom: 0; }
.na-body sup { color: var(--na-accent); font-weight: 700; margin-left: 1px; }
.na-muted { color: var(--na-muted); }
.na-small { font-size: 0.85rem; }
.na-divider { border-top: var(--na-border); margin-top: 6px; padding-top: 6px; }
.na-original-item { padding: 8px 0 10px 12px; border-left: 3px solid var(--na-ink); margin: 6px 0; }
.na-original { font-size: 0.92rem; line-height: 1.5; font-weight: 400; white-space: pre-wrap; overflow-wrap: anywhere; }
.na-section { font-family: var(--na-display); font-size: 1.2rem; font-weight: 800; text-transform: uppercase; margin: 22px 2px 0; padding-bottom: 2px; border-bottom: var(--na-border); }
.na-count { color: var(--na-text); font-size: 0.85rem; font-weight: 700; }
.na-act.q-btn { color: var(--na-ink); border-radius: var(--na-radius); }
.na-act.q-btn:hover { background: var(--na-yellow); }
.na-act--on.q-btn { color: var(--na-accent); }
.na-card .q-expansion-item .q-item { padding: 2px 0; min-height: 32px; color: var(--na-text); font-size: 0.85rem; font-weight: 700; }
.na-card .q-expansion-item .q-item__section--avatar { min-width: 26px; padding-right: 6px; }
.na-card .q-expansion-item .q-focus-helper { display: none; }
.na-card .q-expansion-item .q-icon { font-size: 18px; color: var(--na-ink); }

.na-editor textarea { font-size: 0.9rem; line-height: 1.5; }
.na-card .q-table__card { border: none; border-radius: 0; background: transparent; box-shadow: none; }

/* Списки (вакансии) */
.na-list { background: var(--na-surface); border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow); padding: 4px 18px; }
.na-row { padding: 12px 0; border-bottom: 1.5px solid var(--na-ink); }
.na-row:last-child { border-bottom: none; }
.na-row-title { font-weight: 700; color: var(--na-text); }
.na-row-title:hover { color: var(--na-accent); text-decoration: none; }

/* Таблицы */
.q-table__card {
  background: var(--na-surface); border: var(--na-border); border-radius: var(--na-radius); box-shadow: var(--na-shadow);
}
.q-table thead th { color: var(--na-ink); font-weight: 800; font-size: 0.8rem; text-transform: uppercase; border-bottom: var(--na-border); }
.q-table tbody td { font-size: 0.9rem; border-color: #CFCFCF; }
.q-table tbody tr:hover { background: var(--na-surface-2); }
.q-table__bottom { border-top: var(--na-border); font-weight: 400; }
.q-table__bottom:not(.q-table__bottom--nodata) { border-top: var(--na-border); }
.q-table__bottom .q-btn { font-weight: 400; }

/* Флажки */
.q-checkbox__bg { border: 2px solid var(--na-ink); border-radius: var(--na-radius); }
"""


def apply_theme() -> None:
    """PURPOSE: attach the palette and the CSS to the current page.
    INVARIANTS: called from layout.build_layout, i.e. once for every page load.
    """
    ui.colors(**PALETTE)
    ui.add_css(CSS)
