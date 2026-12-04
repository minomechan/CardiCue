# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Small reusable UI pieces + design tokens with dark mode support."""
import reflex as rx

# --------------------------------------------------------------------------------------
# Design tokens
#
# Every colour below is a CSS variable, defined once for light and once for dark mode in
# THEME_CSS (injected from clinic_app.py). Components reference the variables, so a surface and
# the text that sits on it always switch together - no more light text on a white card.
# Contrast targets: body text >= 7:1, muted text >= 4.5:1, status text >= 4.5:1 (WCAG AA).
# --------------------------------------------------------------------------------------
NAVY = "var(--cc-text)"            # primary text / headings
MUTED = "var(--cc-muted)"          # secondary text
BLUE = "var(--cc-accent)"          # accent text, icons, links (readable on surface AND on tint)
ACCENT_SOLID = "var(--cc-accent-solid)"   # filled accent backgrounds that carry WHITE text
BG = "var(--cc-bg)"                # page background
SURFACE = "var(--cc-surface)"      # cards, header, sidebar, dialogs
SURFACE_ALT = "var(--cc-surface-alt)"     # toolbars, input bars, received chat bubbles
BORDER = "var(--cc-border)"
TINT = "var(--cc-tint)"            # icon tiles, panel headers
TINT_SOFT = "var(--cc-tint-soft)"
TINT_BORDER = "var(--cc-tint-border)"
ICON_MUTED = "var(--cc-icon-muted)"       # decorative / unselected icons (>= 3:1)
SUCCESS = "var(--cc-success)"
SUCCESS_BG = "var(--cc-success-bg)"
SUCCESS_BORDER = "var(--cc-success-border)"
DANGER = "var(--cc-danger)"
DANGER_TITLE = "var(--cc-danger-title)"
DANGER_BG = "var(--cc-danger-bg)"
DANGER_BORDER = "var(--cc-danger-border)"
WARN = "var(--cc-warn)"

_LIGHT = {
    "bg": "#F3F7FD", "surface": "#FFFFFF", "surface-alt": "#F4F7FC", "border": "#CFDBEE",
    "text": "#0B2A5B", "muted": "#3F4F6B",
    "accent": "#1460CF", "accent-solid": "#1D5FD1",
    "tint": "#E3EEFD", "tint-soft": "#EAF2FD", "tint-border": "#B5CFF7",
    "hover": "#EBF2FC", "nav-active": "#DCEAFD", "icon-muted": "#66778F",
    "success": "#133E77", "success-bg": "#EAF1F8", "success-border": "#B5C7E3",
    "danger": "#C0222F", "danger-title": "#AE1D2A", "danger-bg": "#FDECEE", "danger-border": "#F1B9C0",
    "warn": "#8A5A0B", "shadow": "0 1px 3px rgba(16,42,90,.08)",
    "ev1-bg": "#D3F1EC", "ev1-bar": "#0F8F83",
    "ev2-bg": "#E7DCFB", "ev2-bar": "#7C3AED",
    "ev3-bg": "#D8E7FD", "ev3-bar": "#2563EB",
    "ev4-bg": "#FADCE9", "ev4-bar": "#DB2777",
    "ev5-bg": "#FBEAC6", "ev5-bar": "#B45309",
    "ev6-bg": "#D8F1DE", "ev6-bar": "#15803D",
    "ev7-bg": "#FADBDE", "ev7-bar": "#C0222F",
    "ev8-bg": "#E1E7F0", "ev8-bar": "#475569",
}
_DARK = {
    "bg": "#0B1220", "surface": "#131D31", "surface-alt": "#18243A", "border": "#2D3E5C",
    "text": "#E8EEF9", "muted": "#B8C5DB",
    "accent": "#7DB2FF", "accent-solid": "#2563EB",
    "tint": "#1C3158", "tint-soft": "#172A4B", "tint-border": "#33538A",
    "hover": "#1A2842", "nav-active": "#1F3A6A", "icon-muted": "#8091B0",
    "success": "#4ADE80", "success-bg": "#11301F", "success-border": "#21603E",
    "danger": "#FF909B", "danger-title": "#FFA6AF", "danger-bg": "#3A1822", "danger-border": "#74303D",
    "warn": "#F6C76B", "shadow": "0 4px 10px rgba(0,0,0,.35)",
    "ev1-bg": "#0F3B3A", "ev1-bar": "#2DD4BF",
    "ev2-bg": "#33265E", "ev2-bar": "#A78BFA",
    "ev3-bg": "#1B3566", "ev3-bar": "#60A5FA",
    "ev4-bg": "#5A1E3D", "ev4-bar": "#F472B6",
    "ev5-bg": "#4A3512", "ev5-bar": "#FBBF24",
    "ev6-bg": "#17432B", "ev6-bar": "#4ADE80",
    "ev7-bg": "#5A2029", "ev7-bar": "#FF8F9B",
    "ev8-bg": "#2B3648", "ev8-bar": "#94A3B8",
}


def _vars(d: dict) -> str:
    return "".join(f"--cc-{k}:{v};" for k, v in d.items())


# Global stylesheet: colour variables for both modes + sidebar / table-row styling.
THEME_CSS = (
    f":root{{{_vars(_LIGHT)}color-scheme:light;}}"
    f"html.dark,html.dark-theme{{{_vars(_DARK)}color-scheme:dark;}}"
    # printed documents are always light
    f"@media print{{html.dark,html.dark-theme{{{_vars(_LIGHT)}color-scheme:light;}}}}"
    "html body{background:var(--cc-bg);}"
    # ---- sidebar navigation ----
    "html body .nav-group-btn{display:flex;align-items:center;gap:12px;width:100%;padding:10px 14px;border:0;"
    "border-radius:10px;background:transparent;color:var(--cc-text);font:inherit;font-size:15px;font-weight:600;"
    "text-align:left;cursor:pointer;}"
    "html body .nav-group-btn:hover{background:var(--cc-hover);}"
    "html body .nav-group-btn.has-active{color:var(--cc-accent);}"
    "html body .nav-group-btn .chev{margin-left:auto;display:inline-flex;transition:transform .15s ease;}"
    "html body .nav-group-btn .chev.open{transform:rotate(180deg);}"
    "html body .nav-sub{display:flex;flex-direction:column;gap:2px;margin:2px 0 8px 24px;padding-left:10px;"
    "border-left:2px solid var(--cc-border);}"
    "html body .nav-link{display:flex;align-items:center;gap:10px;width:100%;padding:8px 12px;border-radius:8px;"
    "color:var(--cc-text);text-decoration:none;font-size:14px;font-weight:500;}"
    "html body .nav-link.nav-top{gap:12px;padding:10px 14px;font-size:15px;font-weight:600;border-radius:10px;}"
    "html body .nav-link:hover{background:var(--cc-hover);}"
    "html body .nav-link.is-active{background:var(--cc-nav-active);color:var(--cc-accent);font-weight:600;}"
    "html body .nav-link:focus-visible,html body .nav-group-btn:focus-visible"
    "{outline:2px solid var(--cc-accent);outline-offset:2px;}"
    # ---- section tabs (related pages of the current sidebar category) ----
    "html body .sec-tabs{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:14px;}"
    "html body .sec-label{font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--cc-muted);margin-right:6px;}"
    "html body .sec-tab{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;"
    "border:1px solid var(--cc-border);background:var(--cc-surface);color:var(--cc-text);font-size:13px;font-weight:500;text-decoration:none;}"
    "html body .sec-tab:hover{background:var(--cc-hover);}"
    "html body .sec-tab.is-active{background:var(--cc-accent-solid);border-color:var(--cc-accent-solid);color:#fff;font-weight:600;}"
    "html body .sec-tab:focus-visible{outline:2px solid var(--cc-accent);outline-offset:2px;}"
    # ---- calendar time grid ----
    "html body .cal-slot{cursor:pointer;border-top:1px solid var(--cc-border);}"
    "html body .cal-slot.half{border-top:1px dashed var(--cc-border);opacity:.8;}"
    "html body .cal-slot:hover{background:var(--cc-hover);}html body .cal-slot:focus-visible{outline:2px solid var(--cc-accent);outline-offset:-2px;background:var(--cc-tint);}"
    "html body .cal-ev{cursor:pointer;overflow:hidden;transition:filter .1s;}"
    # the events layer ignores the mouse so empty slots underneath stay clickable; the blocks themselves must opt back IN
    # (pointer-events is inherited, so without this the shift / appointment blocks could not be clicked at all)
    "html body .cal-evlayer>.cal-ev{pointer-events:auto;}html body .cal-ev:focus-visible{outline:2px solid var(--cc-accent);outline-offset:1px;}"
    "html body .cal-ev.cal-v{writing-mode:vertical-rl;text-orientation:mixed;padding:6px 3px;display:flex;gap:4px;align-items:flex-start;}"
    "html body .cal-ev.cal-v>*{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-height:100%;}"
    "html body .cal-ev:hover{filter:brightness(.96);box-shadow:0 2px 8px rgba(0,0,0,.18);z-index:3;}"
    # ---- dashboard docking layout ----
    "html body .cc-dock .cc-root{display:flex;flex-direction:column;width:100%;}"
    "html body .cc-split{display:flex;min-width:0;width:100%;}"
    "html body .cc-split.row{flex-direction:row;align-items:stretch;}"
    "html body .cc-split.col{flex-direction:column;}"
    "html body .cc-split.row>.cc-node{flex:var(--w,1) 1 0%;min-width:0;}"
    "html body .cc-split.col>.cc-node{flex:0 0 auto;min-width:0;}"
    "html body .cc-gutter{flex:0 0 16px;}"
    "html body .cc-leaf{display:flex;flex-direction:column;min-width:0;position:relative;}"
    "html body .cc-panel{flex:1 1 auto;min-height:0;position:relative;display:flex;flex-direction:column;border-radius:14px;}"
    "html body .cc-split.row .cc-split.col>.cc-node:last-child{flex:1 1 auto;}"  # a column beside a taller panel: its last card fills the gap (aligned bottoms)
    "html body .cc-dock.cc-fitting .cc-split.col>.cc-node{flex:0 0 auto !important;}"  # while dock.js measures how many follow-up rows fit
    "html body #cc-fu-list>*:nth-child(-n+3){display:flex;}html body #cc-fu-list>*:nth-child(n+4){display:none;}"  # before dock.js has measured
    "html body #cc-fu-list>.cc-fu-show{display:flex !important;}html body #cc-fu-list>.cc-fu-off{display:none !important;}"
    "html body .cc-body{flex:1 1 auto;display:flex;flex-direction:column;min-height:0;min-width:0;container-type:inline-size;container-name:ccp;}"
    "html body .cc-body>*{flex:1 1 auto;}"
    "html body .cc-leaf[style*='height'] .cc-body{overflow:auto;}"
    # panels adapt to whatever size they are resized to: grids re-flow (auto-fit), long words wrap, nothing is clipped
    "html body .cc-body{overflow-wrap:anywhere;word-break:normal;}"
    "html body .cc-body h1,html body .cc-body h2,html body .cc-body h3,html body .cc-body h4{overflow-wrap:break-word;hyphens:auto;}"
    "html body .cc-kpis>*{min-width:0;}"
    "html body .cc-kpis .rt-Heading{font-size:clamp(24px,9cqi,40px);line-height:1.1;}"
    "@container ccp (max-width:420px){html body .cc-body .rt-Heading.rt-r-size-5{font-size:18px;}"
    "html body .cc-body .rt-Table{font-size:12px;}}"
    # appointment availability slots
    "html body .slot-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(88px,1fr));gap:6px;width:100%;}"
    "html body .slot{border:1px solid var(--cc-border);border-radius:8px;padding:6px 4px;font:inherit;font-size:13px;font-weight:600;background:var(--cc-surface);color:var(--cc-text);}"
    "html body .slot-free{cursor:pointer;border-color:var(--cc-success-border);}"
    "html body .slot-free:hover{background:var(--cc-hover);}"
    "html body .slot-sel{background:var(--cc-accent);color:#fff;border-color:var(--cc-accent);cursor:pointer;}"
    "html body .slot-busy{background:var(--cc-danger-bg);color:var(--cc-danger);border-color:var(--cc-danger-border);text-decoration:line-through;cursor:not-allowed;}"
    "html body .slot.dot{display:inline-block;width:12px;height:12px;padding:0;border-radius:4px;}"
    # dashboard global search
    "html body .ss-input.gs-input{padding-left:38px;padding-right:34px;}"
    "html body .wk-grid{border:1px solid var(--cc-border);border-radius:12px;background:var(--cc-surface);overflow-x:auto;}"
    "html body .wk-inner{min-width:640px;}"
    "html body .wk-row{display:grid;grid-template-columns:150px repeat(7,minmax(0,1fr));border-top:1px solid var(--cc-border);}"
    "html body .wk-hrow{border-top:0;border-bottom:1px solid var(--cc-border);}"
    "html body .wk-who{padding:10px 12px;min-width:0;display:flex;flex-direction:column;justify-content:center;}"
    "html body .wk-head{display:flex;flex-direction:column;align-items:center;gap:4px;padding:8px 0;border-left:1px solid var(--cc-border);}"
    "html body .wk-num{width:32px;height:32px;border-radius:50%;font-size:17px;font-weight:600;}"
    "html body .wk-cell{padding:6px;border-left:1px solid var(--cc-border);display:flex;align-items:center;min-width:0;}"
    "html body .wk-head.today,html body .wk-cell.today{background:var(--cc-tint-soft);}"
    "html body .wk-shift{width:100%;border-radius:6px;padding:4px 6px;box-sizing:border-box;overflow:hidden;}"
    "html body .wk-off{width:100%;text-align:center;}"
    "html body .gs-box{width:min(420px,100%);}html body .gs-input{text-overflow:ellipsis;}html body .gs-wrap{position:relative;}"
    "html body .gs-input{padding-left:34px;}html body .gs-ic{position:absolute;left:10px;top:50%;transform:translateY(-50%);z-index:1;pointer-events:none;}"
    "html body .gs-x{position:absolute;right:6px;top:50%;transform:translateY(-50%);}"
    "html body .gs-list{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:30;max-height:320px;overflow:auto;min-width:300px;}"
    "html body .gs-row{display:flex;align-items:center;gap:10px;width:100%;text-align:left;}"
    "html body .gs-kind{flex:0 0 78px;font-size:11px;font-weight:700;color:var(--cc-muted);text-transform:uppercase;}"
    "html body .gs-main{display:flex;flex-direction:column;min-width:0;}html body .gs-main small{color:var(--cc-muted);}"
    # Quick Actions tiles
    "html body .qa-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;width:100%;}"
    "html body .qa-tile{display:flex;align-items:center;gap:12px;min-width:0;padding:10px 14px;border:1px solid var(--cc-border);border-radius:12px;"
    "background:var(--cc-surface);color:var(--cc-navy);font:inherit;font-weight:600;font-size:14px;cursor:pointer;text-align:left;transition:box-shadow .12s,border-color .12s;}"
    "html body .qa-tile:hover{border-color:var(--cc-accent);box-shadow:0 2px 8px rgba(0,0,0,.08);}"
    "html body .qa-tile:focus-visible{outline:2px solid var(--cc-accent);outline-offset:2px;}"
    "html body .qa-ic{flex:0 0 36px;width:36px;height:36px;border-radius:10px;background:var(--cc-tint);}"
    "html body .qa-lb{min-width:0;overflow-wrap:anywhere;line-height:1.25;}"
    "html body .cc-chrome,html body .cc-resize,html body .cc-tray{display:none;}"
    "html body .cc-editing .cc-tray{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:14px;}"
    "html body .cc-hint{font-size:13px;color:var(--cc-muted);margin-right:6px;}"
    "html body .cc-chip{border:1px dashed var(--cc-tint-border);background:var(--cc-surface);color:var(--cc-accent);border-radius:999px;"
    "padding:5px 12px;font:600 13px inherit;cursor:pointer;}"
    "html body .cc-chip:hover{background:var(--cc-hover);}"
    "html body .cc-editing .cc-chrome{display:flex;align-items:center;gap:8px;padding:7px 10px;margin-bottom:6px;background:var(--cc-tint);"
    "border:1px solid var(--cc-tint-border);border-radius:10px;cursor:grab;user-select:none;touch-action:none;color:var(--cc-text);}"
    "html body .cc-editing .cc-chrome:active{cursor:grabbing;}"
    "html body .cc-chrome .cc-title{font-size:13px;font-weight:700;flex:1;}"
    "html body .cc-chrome .cc-x{display:inline-flex;border:0;background:transparent;color:var(--cc-muted);padding:3px;border-radius:6px;cursor:pointer;}"
    "html body .cc-chrome .cc-x:hover{background:var(--cc-hover);color:var(--cc-danger);}"
    "html body .cc-editing .cc-panel{outline:2px dashed var(--cc-tint-border);outline-offset:3px;}"
    "html body .cc-editing .cc-body{pointer-events:none;}"
    "html body .cc-editing .cc-panel.cc-src{opacity:.35;}"
    "html body .cc-editing .cc-resize{display:block;height:12px;margin-top:6px;cursor:ns-resize;border-radius:6px;"
    "background:repeating-linear-gradient(90deg,var(--cc-tint-border) 0 6px,transparent 6px 12px);opacity:.7;}"
    "html body .cc-editing .cc-split.row>.cc-gutter{cursor:col-resize;position:relative;}"
    "html body .cc-editing .cc-split.row>.cc-gutter::after{content:'';position:absolute;left:6px;right:6px;top:0;bottom:0;border-radius:4px;"
    "background:var(--cc-tint-border);opacity:.8;}"
    "html body .cc-editing .cc-split.row>.cc-gutter:hover::after{background:var(--cc-accent);}"
    "html body .cc-drop{position:fixed;z-index:9999;pointer-events:none;border:2px dashed var(--cc-accent);border-radius:10px;"
    "background:color-mix(in srgb,var(--cc-accent) 18%,transparent);transition:left .06s,top .06s,width .06s,height .06s;}"
    "html body .cc-drop[data-zone='center']{border-style:solid;}"
    "html body .cc-ghost{position:fixed;z-index:10000;pointer-events:none;padding:6px 12px;border-radius:8px;background:var(--cc-surface);"
    "border:1px solid var(--cc-accent);color:var(--cc-text);font:700 13px inherit;box-shadow:0 6px 18px rgba(0,0,0,.25);white-space:nowrap;}"
    "html body .cc-panel,html body .cc-body>*{min-width:0;max-width:100%;}html body .cc-panel{min-height:96px;}"
    "html body .cc-split.row>.cc-node{min-width:min(300px,100%);}html body .cc-body{overflow-x:auto;}"
    "@media (max-width:1199px){html body .cc-split.row{flex-direction:column;}html body .cc-split.row>.cc-node{flex:0 0 auto;}"
    "html body .cc-split.row>.cc-gutter{display:none;}html body .cc-split.row>.cc-leaf{margin-bottom:16px;}}"
    "@media (max-width:1199px){html body .cc-chip,html body .cc-editing .cc-chrome{display:none;}}"
    # ---- hover / selection-only row checkboxes ----
    "html body .sel-cb{opacity:0;transition:opacity .12s;display:inline-flex;}"
    "html body tr:hover .sel-cb,html body thead:hover .sel-cb,html body .sel-cb.on,html body .sel-cb:focus-within,"
    "html body .has-sel .sel-cb{opacity:1;}"
    "@media (hover:none){html body .sel-cb{opacity:1;}}"
    # ---- searchable select (native datalist + our own chevron / clear) ----
    "html body .ss-wrap{position:relative;display:inline-flex;align-items:center;min-width:170px;}"
    "html body .ss-wrap.block{display:flex;width:100%;}"
    "html body .ss-input{width:100%;height:40px;padding:0 54px 0 12px;border:1px solid var(--cc-border);border-radius:8px;"
    "background:var(--cc-surface);color:var(--cc-text);font:inherit;font-size:15px;}"
    "html body .ss-input.sm{height:32px;font-size:13px;padding-right:48px;}"
    "html body .ss-input::-webkit-calendar-picker-indicator{display:none!important;}"
    "html body .ss-input:focus-visible{outline:2px solid var(--cc-accent);outline-offset:1px;}"
    "html body .ss-icons{position:absolute;right:8px;top:0;bottom:0;display:flex;align-items:center;gap:4px;color:var(--cc-muted);}"
    "html body .ss-x{border:0;background:transparent;color:var(--cc-muted);cursor:pointer;display:inline-flex;padding:2px;border-radius:6px;}"
    "html body .ss-x:hover{background:var(--cc-hover);color:var(--cc-danger);}"
    "html body .ss-chev{pointer-events:none;display:inline-flex;}"
    # ---- numeric alignment ----
    "html body td.num,html body th.num{text-align:right;font-variant-numeric:tabular-nums;}"
    # ---- CardiCue Assistant: keep the page (tables / pagination) reachable beside the open chat ----
    # ---- table rows ----
    "html body .row-hover:hover{background:var(--cc-hover);}"
    "html body .row-click{cursor:pointer;}html body .id-link{background:none;border:0;padding:0;font:inherit;font-weight:700;color:var(--cc-text);cursor:pointer;}"
    "html body .id-link:hover{color:var(--cc-accent);text-decoration:underline;}html body .id-link:focus-visible{outline:2px solid var(--cc-accent);outline-offset:2px;}"
    "html body .row-click:focus-visible{outline:2px solid var(--cc-accent);outline-offset:-2px;}"
    "html body .cc-alert{display:flex;gap:10px;align-items:flex-start;padding:10px 14px;border-radius:12px;"
    "background:var(--cc-danger-bg);border:1px solid var(--cc-danger-border);color:var(--cc-danger-title);font-weight:600;}"
    "html body .cc-skip{position:absolute;left:-999px;top:0;z-index:99999;background:var(--cc-surface);color:var(--cc-text);padding:8px 14px;}"
    "html body .cc-skip:focus{left:8px;top:8px;}"
    # ---- pinned patient chips (x sits INSIDE the chip's right edge) ----
    "html body .pt-chip{display:inline-flex;align-items:center;max-width:250px;border:1px solid var(--cc-tint-border);border-radius:999px;"
    "background:var(--cc-tint);color:var(--cc-text);padding:0 4px 0 2px;}"
    "html body .pt-chip.active{border-color:var(--cc-accent);box-shadow:0 0 0 1px var(--cc-accent);}"
    "html body .fx-pill{display:inline-flex;align-items:center;gap:8px;padding:8px 14px;border-radius:999px;border:1px solid transparent;"
    "background:var(--cc-surface-alt);color:var(--cc-text);font-size:14px;cursor:pointer;}"
    "html body .fx-pill:hover{background:var(--cc-hover);}"
    "html body .fx-pill.on{border-color:var(--cc-accent);background:var(--cc-surface);}"
    "html body .fx-list{border:1px solid var(--cc-border);border-radius:10px;padding:10px;background:var(--cc-surface);}"
    "html body .fx-opt{display:flex;align-items:center;gap:10px;padding:7px 6px;border-radius:6px;cursor:pointer;font-size:14px;color:var(--cc-text);}"
    "html body .fx-opt:hover{background:var(--cc-hover);}"
    "html body .fx-pop{padding:16px;}"
    "html body .date-range{transition:background .15s,border-color .15s;}"
    "html body .date-range:focus-within{border-color:var(--cc-accent);background:var(--cc-tint-soft);}"
    "html body .date-range input[type=date]{background:var(--cc-tint-soft);}"
    "html body .date-range input[type=date]:focus{background:var(--cc-tint);}"
    "html body .pt-chip-more{padding:4px 10px;cursor:pointer;font-weight:600;color:var(--cc-navy);background:var(--cc-surface);}"
    "html body .pt-chip.crit{background:var(--cc-danger-bg);border-color:var(--cc-danger-border);}"
    "html body .pt-chip-main{display:inline-flex;align-items:center;gap:6px;min-width:0;border:0;background:transparent;color:inherit;"
    "font:inherit;font-size:13px;font-weight:600;padding:5px 4px 5px 10px;cursor:pointer;border-radius:999px;}"
    "html body .pt-chip-text{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:170px;}"
    "html body .pt-chip-x{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;width:22px;height:22px;border:0;"
    "border-radius:50%;background:transparent;color:var(--cc-muted);cursor:pointer;}"
    "html body .pt-ov-main{display:flex;flex:1;align-items:center;gap:8px;min-width:0;border:0;background:transparent;color:var(--cc-text);"
    "font:inherit;font-size:13px;font-weight:600;padding:7px 8px;border-radius:8px;cursor:pointer;text-align:left;}"
    "html body .pt-ov-main:hover{background:var(--cc-hover);}"
    "html body .pt-ov-main:focus-visible{outline:2px solid var(--cc-accent);outline-offset:1px;}"
    "html body .pt-chip-more:hover{background:var(--cc-hover);}"
    "html body .pt-chip-x:hover{background:var(--cc-hover);color:var(--cc-danger);}"
    "html body .pt-chip-main:focus-visible,html body .pt-chip-x:focus-visible{outline:2px solid var(--cc-accent);outline-offset:1px;}"
    # ---- form checklist: persistent right column from 560px up (also inside the quick-action modal / narrow windows) ----
    "@media (min-width:560px){html body .cc-form-split{flex-direction:row!important;align-items:flex-start!important;gap:16px!important;}"
    "html body .cc-form-split>.cc-form-helper{width:250px!important;position:sticky!important;top:8px!important;flex:0 0 250px!important;}}"
    "@media (min-width:900px){html body .cc-form-split>.cc-form-helper{width:300px!important;flex-basis:300px!important;}}"
    "@media (min-width:1100px){html body .cc-form-split>.cc-form-helper{width:320px!important;flex-basis:320px!important;}}"
    "html body .cc-form-split>*:first-child{min-width:0;}"
    "html.cc-embed body .cc-form-split>.cc-form-helper{max-height:calc(100vh - 32px);overflow-y:auto;}"
    # ---- toolbar spacing ----
    "html body .cc-list{--cc-list-fs:13px;}html body .cc-list .rt-TableCell,html body .cc-list .rt-TableColumnHeaderCell{font-size:var(--cc-list-fs);}"
    # NOTE: never set box-shadow on .act-col: Radix draws the row separator lines as an inset box-shadow, so overriding it
    # made the Actions column lose its row lines and look detached from the table. The scroll hint is a ::before gradient instead.
    "html body .cc-list .act-col{position:sticky;right:0;z-index:2;background:var(--cc-surface);padding-left:10px;}"
    # Crisp 1px divider on the sticky Actions column ONLY while the table really scrolls sideways (class cc-overflow, set by the
    # cc-scroll-watch script in clinic_app.py). When every column fits there is no shadow/border (no gray smudge above the footer).
    "html body .cc-list.cc-overflow .act-col{border-left:1px solid #E2E8F0;}"
    "html body .cc-list .cell-balance{padding-right:24px;}"
    "html body .al-severe{background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;}"
    "html body .al-moderate{background:#FFFBEB;color:#B45309;border:1px solid #FDE68A;}"
    "html body .al-mild{background:#FEFCE8;color:#854D0E;border:1px solid #FEF08A;}"
    # ---- fixed table grid: same column widths + same row height on every page (nothing is cut: long text wraps inside its cell) ----
    "html body .cc-fixed .rt-TableRootTable{table-layout:fixed;width:100%;min-width:calc(var(--cc-cols,0px) + var(--cc-extra,0px));}"
    "html body .cc-fixed .rt-TableCell{height:48px;box-sizing:border-box;vertical-align:middle;overflow-wrap:break-word;}"
    "html body .cc-fixed .rt-TableColumnHeaderCell{height:44px;box-sizing:border-box;vertical-align:middle;}"
    "html body .cc-fixed.cc-tall5{min-height:calc(44px + 5 * 48px + 2px);}"
    "html body .cc-fixed.cc-tall{min-height:calc(44px + 10 * 48px + 2px);}"  # PAGE_SIZE = 10: the footer / pager stays put on a short last page
    "html body .cc-list .row-hover:hover .act-col{background:var(--cc-hover);}"
    # selected rows: the sticky Actions cell keeps its own opaque background, so it must take the row's selection tint too
    "html body .cc-list .row-sel .act-col,html body .cc-list .row-sel:hover .act-col{background:var(--cc-tint-soft);}"
    # table text uses the primary text colour (Radix gray fell below WCAG AA on the tinted background)
    "html body .cc-list .rt-TableCell,html body .cc-body .rt-TableCell{color:var(--cc-text);}"
    # ---- dashboard: Today's Patients filter pills, follow-ups, status pills (audit 2.1 / 2.2 / 2.3) ----
    "html body .tp-pill{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border-radius:999px;border:1px solid var(--cc-border);"
    "background:var(--cc-surface);color:var(--cc-text);font:inherit;font-size:13px;font-weight:600;cursor:pointer;white-space:nowrap;}"
    "html body .tp-pill:hover{background:var(--cc-hover);}"
    "html body .tp-pill.on{background:var(--cc-accent-solid);border-color:var(--cc-accent-solid);color:#fff;}"
    "html body .tp-pill .n{font-size:12px;opacity:.85;}"
    "html body .tp-pill:focus-visible{outline:2px solid var(--cc-accent);outline-offset:2px;}"
    "html body .st-pill{cursor:pointer;display:inline-flex;align-items:center;gap:2px;border-radius:999px;}"
    "html body .st-pill:hover{filter:brightness(.96);box-shadow:0 0 0 2px var(--cc-tint-border);}"
    "html body .stale-flag{display:inline-flex;vertical-align:middle;margin-right:4px;color:var(--cc-warn);}"
    "html body .cc-list .rt-TableCell,html body .cc-list .rt-TableColumnHeaderCell{padding-left:6px;padding-right:6px;}"
    "html body .cc-tb-left>*{margin:0;}"
    # ---- quick-action popup (iframe of the form page) ----
    "html body .cc-quick{position:fixed;inset:0;z-index:9000;background:rgba(8,16,32,.55);display:flex;align-items:center;justify-content:center;padding:16px;}"
    "html body .cc-quick-box{display:flex;flex-direction:column;width:min(1180px,100%);height:min(90vh,880px);background:var(--cc-surface);"
    "border:1px solid var(--cc-border);border-radius:14px;box-shadow:0 20px 60px rgba(0,0,0,.4);overflow:hidden;}"
    "html body .cc-quick-head{display:flex;align-items:center;justify-content:space-between;padding:10px 16px;background:var(--cc-tint);"
    "border-bottom:1px solid var(--cc-border);color:var(--cc-text);}"
    "html body .cc-quick-x{border:0;background:transparent;color:var(--cc-text);font-size:24px;line-height:1;cursor:pointer;padding:0 6px;border-radius:6px;}"
    "html body .cc-quick-x:hover{background:var(--cc-hover);}"
    # a dialog inside the popup dims the popup's own title bar too (same colour as the dialog's overlay, sent by the iframe)
    "html body .cc-quick-head{position:relative;}"
    "html body .cc-quick.cc-dim .cc-quick-head::after{content:'';position:absolute;inset:0 0 -1px 0;background:var(--cc-dim,rgba(0,0,0,.4));pointer-events:auto;}"
    "html body .cc-quick-box{transition:border-color .12s;}"
    "html body .cc-quick.cc-dim .cc-quick-box{border-color:color-mix(in srgb,var(--cc-border) 58%,#000);}"
    # no "Built with Reflex" badge (belt and braces next to show_built_with_reflex=False)
    "html body a[href*='reflex.dev']{display:none!important;}"
    "html body .cc-quick-box iframe{flex:1;width:100%;border:0;background:var(--cc-bg);}"
    # embedded page (inside the popup): no app chrome
    "html.cc-embed body .cc-hdr,html.cc-embed body .cc-side,html.cc-embed body .cc-sec,html.cc-embed body .cc-chat{display:none!important;}"
    "html.cc-embed body #main-content{max-width:none;padding:14px;margin:0;}"
    # ---- floating pill dock for batch selection (no layout jump: the table never moves) ----
    "html body .sel-dock{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);z-index:40;display:flex;align-items:center;gap:14px;"
    "padding:8px 10px 8px 16px;border-radius:999px;background:var(--cc-surface);border:1px solid var(--cc-tint-border);"
    "box-shadow:0 10px 30px rgba(0,0,0,.28);max-width:calc(100vw - 24px);flex-wrap:wrap;justify-content:center;}"
    "@media (min-width:1024px){html body .sel-dock{left:calc(50% + 125px);}}"
    "html body .sel-dock .sel-count{font-weight:700;color:var(--cc-text);white-space:nowrap;}"
    "html body #main-content{padding-bottom:96px;}"
    # ---- helper / hint text under inputs ----
    "html body .cc-hint-text{font-size:12px;color:var(--cc-muted);margin-top:4px;}"
    "html body .cc-hint-text.warn{color:var(--cc-warn);}"
    # ---- inline combobox list (print dialog): flows inside the dialog so it can never be clipped ----
    "html body .cb-list{margin-top:4px;max-height:176px;overflow-y:auto;border:1px solid var(--cc-border);border-radius:8px;background:var(--cc-surface);width:100%;}"
    "html body .cb-opt{display:block;width:100%;text-align:left;padding:8px 12px;border:0;background:transparent;color:var(--cc-text);font:inherit;font-size:14px;cursor:pointer;}"
    "html body .cb-opt:hover,html body .cb-opt:focus-visible{background:var(--cc-hover);outline:none;}"
    # ---- activity feed (visit history) ----
    "html body .hist-row{display:grid;grid-template-columns:110px 1fr;gap:4px 14px;padding:10px 4px;border-top:1px solid var(--cc-border);}"
    "html body .hist-day{grid-column:1 / -1;font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--cc-muted);padding-top:10px;}"
    "@media (max-width:560px){html body .hist-row{grid-template-columns:1fr;}}"
)

CARD = dict(background=SURFACE, border=f"1px solid {BORDER}", border_radius="14px", box_shadow="var(--cc-shadow)")

# Input field styles - avoid gray background fill that obscures text
INPUT_BASE = dict(size="3", width="100%", variant="surface")
INPUT_ERROR = dict(color_scheme="red", variant="surface")
INPUT_DEFAULT = dict(color_scheme="blue", variant="surface")


_CRITICAL = ["Critical BP", "Critical SpO2", "High Fever", "Life-threatening"]


def status_badge(value, size: str = "2", overrides: dict | None = None) -> rx.Component:
    """Status pill. Colour never carries meaning alone: red/green/amber states also get an icon (WCAG 1.4.1).

    `overrides` ({"Pending": "red"}) comes from ModuleCfg.status_severity so a status can differ per module.
    """
    base = {s: c for c, lst in _STATUS.items() for s in lst}
    if overrides:
        base.update(overrides)
    cases = list(base.items())
    color = rx.match(value, *cases, "gray")
    icons = {"red": "triangle-alert", "amber": "clock", "green": "circle-check"}
    icon = rx.match(value, *[(s, rx.icon(icons[c], size=12)) for s, c in cases if c in icons], rx.fragment())
    variant = rx.match(value, *[(s, "solid") for s in _CRITICAL], "soft")
    return rx.badge(icon, value, color_scheme=color, variant=variant, radius="full", size=size)


def allergy_badge(text) -> rx.Component:
    """Single red chip (used where only one string is known); 'None recorded' stays quiet."""
    return rx.cond(text == "None recorded",
                   rx.text("None recorded", size="1", color=MUTED),
                   rx.badge(rx.icon("triangle-alert", size=12), text, color_scheme="red", variant="soft", radius="full",
                            size="2", white_space="normal", title="Active allergies - check before prescribing"))


def allergy_cell_badges(r) -> rx.Component:
    """Allergy chips coloured by severity: Severe/Life-threatening = red + warning icon, Moderate = amber, Mild = yellow."""
    def chip(key, scheme, cls, icon, title):
        return rx.cond(r[key] != "", rx.badge(*([rx.icon(icon, size=12)] if icon else []), r[key], color_scheme=scheme, variant="soft",
                                              radius="full", size="2", white_space="normal", class_name=cls, title=title))
    return rx.cond(r["allergy_text"] == "None recorded", rx.text("None recorded", size="1", color=MUTED),
                   rx.flex(chip("allergy_severe", "red", "al-severe", "triangle-alert", "Severe / life-threatening allergy - check before prescribing"),
                           chip("allergy_moderate", "amber", "al-moderate", None, "Moderate allergy"),
                           chip("allergy_mild", "yellow", "al-mild", None, "Mild allergy"),
                           direction="column", align="start", gap="4px"))


_STATUS = {
    "green": ["Completed", "Paid", "Dispensed", "Active", "Seen", "In Stock", "CREATE", "Normal", "Resolved", "Received", "Auto-Completed"],
    "amber": ["Pending", "Draft", "Time off", "Pending Arrival", "Pending Delivery", "Partial", "Mild", "Moderate", "Elevated BP", "Low SpO2", "Low Temp", "Needs Billing Review"],
    "blue": ["In Lobby", "In Room", "Walk-in cutoff", "Sent to Pharmacy", "Created", "UPDATE", "LOGIN", "Scheduled", "DOWNLOAD"],
    "red": ["No Show", "Cancelled", "Out of Stock", "Refunded", "Voided", "DELETE", "Low Stock", "Inactive", "Failed", "Severe",
            "Life-threatening", "High BP", "Low BP", "Fever", "Critical BP", "Critical SpO2", "High Fever"],
    "gray": ["LOGOUT", "SEED"],
}


def page_header(icon: str, title, subtitle, *actions) -> rx.Component:
    return rx.flex(
        rx.hstack(
            rx.center(rx.icon(icon, size=26, color=BLUE), width="52px", height="52px", border_radius="14px",
                      background=TINT, flex_shrink="0"),
            rx.vstack(rx.heading(title, size="6", color=NAVY, weight="bold"),
                      rx.text(subtitle, size="2", color=MUTED), spacing="0", align="start"),
            spacing="3", align="center"),
        rx.spacer(), *actions,
        align="center", wrap="wrap", gap="12px", margin_bottom="18px")


def primary_btn(label: str, icon: str, **kw) -> rx.Component:
    return rx.button(rx.icon(icon, size=16), label, size="3", color_scheme="blue", cursor="pointer", **kw)


def card(*children, **kw) -> rx.Component:
    style = {**CARD, "padding": "20px", **kw}
    return rx.box(*children, **style)


def theme_toggle() -> rx.Component:
    """Dark/light mode toggle (shows a moon in light mode, a sun in dark mode)."""
    return rx.icon_button(
        rx.color_mode_cond(light=rx.icon("moon", size=18), dark=rx.icon("sun", size=18)),
        variant="ghost",
        size="2",
        cursor="pointer",
        on_click=rx.toggle_color_mode,
        title="Toggle dark mode",
        aria_label="Toggle dark mode",
        id="cc-theme-toggle",
    )


_SS_SEQ = [0]


def search_select(options, value, on_pick, placeholder: str = "Select...", all_label: str = "", small: bool = False,
                  block: bool = False, aria: str = "", **kw) -> rx.Component:
    """Type-to-search select built on a native <datalist>: always shows a chevron, shows a clear (x) only when a
    real value is chosen. `on_pick(v)` is called with whatever is typed - the handler must ignore partial text
    (CrudMixin.combo_pick does). `options` may be a Python list or a state Var list."""
    _SS_SEQ[0] += 1
    lid = f"ss-{_SS_SEQ[0]}"
    has_val = (value != "") & (value != all_label) if all_label else (value != "")
    return rx.box(
        rx.el.input(list=lid, default_value=value, key=value, on_change=on_pick, placeholder=placeholder, auto_complete="off",
                    aria_label=aria or placeholder, role="combobox", class_name="ss-input sm" if small else "ss-input"),
        rx.el.datalist(*([rx.el.option(value=o) for o in options] if isinstance(options, list)
                         else [rx.foreach(options, lambda o: rx.el.option(value=o))]), id=lid),
        rx.box(rx.cond(has_val, rx.el.button(rx.icon("x", size=13), type="button", class_name="ss-x", aria_label="Clear " + (aria or "selection"),
                                             on_click=on_pick(all_label if all_label else ""))),
               rx.el.span(rx.icon("chevron-down", size=15), class_name="ss-chev"), class_name="ss-icons"),
        class_name="ss-wrap block" if block else "ss-wrap", **kw)
