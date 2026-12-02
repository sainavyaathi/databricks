"""Light and dark appearance.

Streamlit 1.67 cannot switch its own theme from code, so the app styles its pages itself:
CSS for the page and Streamlit controls, plus HTML for the parts Streamlit would otherwise
colour by its own theme (KPI cards, notes, tables, code). Charts take the same palette.
"""
import re
from html import escape

import pandas as pd

LIGHT = dict(
    bg="#f6f7fb", surface="#ffffff", sidebar="#eceef4", text="#191919", muted="#5b6068",
    border="#d5d9e4", grid="#eceef3", hover="#e8ecf6", blue="#4e79a7", orange="#f28e2b",
    red="#d6574f", green="#3f9d6b", red_fill="rgba(214,87,79,0.13)",
    green_fill="rgba(63,157,107,0.13)", ok="#2f7d54", warn="#9a6a00", bad="#b3261e",
    ok_bg="#e5f3ea", warn_bg="#fbf1d9", bad_bg="#fbe7e6", info_bg="#e6eefb", code_bg="#eef0f6")
DARK = dict(
    bg="#13151a", surface="#1c1f26", sidebar="#181b21", text="#ececf1", muted="#a0a6b2",
    border="#353b47", grid="#272b35", hover="#2a2f3a", blue="#7aa6d1", orange="#f5a04a",
    red="#ef7d76", green="#5cc58c", red_fill="rgba(239,125,118,0.17)",
    green_fill="rgba(92,197,140,0.17)", ok="#5cc58c", warn="#e0b341", bad="#ef7b72",
    ok_bg="#16301f", warn_bg="#3a3115", bad_bg="#3d1e1e", info_bg="#1b2a42", code_bg="#171a20")
PALETTES = {"light": LIGHT, "dark": DARK}
# workload types use their own calm set, apart from the department colours
TYPE_COLORS = {"Jobs": "#3f6c9e", "All-purpose clusters": "#d98c5f", "Notebooks": "#c9a227",
               "Pipelines": "#8a6fa8", "SQL warehouses": "#5fa8a0", "Other": "#a3a8b0"}


def css(mode):
    p = PALETTES[mode]
    variables = ";".join(f"--{k.replace('_', '-')}:{v}" for k, v in p.items())
    return f"""<style>
:root {{ {variables}; color-scheme: {mode}; }}
.stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {{
  background: var(--bg) !important; color: var(--text) !important; }}
[data-testid="stHeader"] {{ background: transparent !important; }}
[data-testid="stSidebar"], [data-testid="stSidebar"] > div {{ background: var(--sidebar) !important; }}
.stApp h1, .stApp h2, .stApp h3, .stApp h4, [data-testid="stMarkdownContainer"],
[data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] li,
[data-testid="stWidgetLabel"] *, [data-testid="stRadio"] label * {{ color: var(--text); }}
/* sidebar pages: icon and name instead of a radio circle */
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child {{
  display: none !important; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] {{
  padding: 7px 10px; border-radius: 8px; width: 100%; box-sizing: border-box; cursor: pointer; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]:hover {{ background: var(--hover); }}
[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] {{
  background: var(--hover); box-shadow: inset 3px 0 0 var(--blue); }}
[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] p {{
  font-weight: 600; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] p {{
  display: flex; align-items: center; gap: 8px; margin: 0; }}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * {{
  color: var(--muted) !important; }}
.ck-muted {{ color: var(--muted) !important; }}
[data-testid="stSelectbox"] [role="group"] {{ background: var(--surface) !important;
  border: 1px solid var(--border) !important; }}
[data-testid="stSelectbox"] input {{ color: var(--text) !important;
  -webkit-text-fill-color: var(--text) !important; background: transparent !important; }}
[data-testid="stSelectbox"] svg {{ fill: var(--muted) !important; color: var(--muted) !important; }}
[data-testid="stSelectboxVirtualDropdown"], [data-testid="portal"] > div,
div:has(> [role="listbox"]), [role="listbox"] {{
  background: var(--surface) !important; border-color: var(--border) !important; }}
[role="option"], [role="option"] * {{ color: var(--text) !important; }}
[role="option"] {{ background: var(--surface) !important; }}
[role="option"]:hover, [role="option"][data-focused="true"],
[role="option"][data-selected="true"], [role="option"][aria-selected="true"] {{
  background: var(--hover) !important; }}
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"] {{
  background: var(--surface) !important; color: var(--text) !important;
  border: 1px solid var(--border) !important; }}
[data-testid="stBaseButton-secondary"] * {{ color: var(--text) !important; }}
button[data-variant="segmented_control"] {{ background: var(--surface) !important;
  border: 1px solid var(--border) !important; }}
button[data-variant="segmented_control"] * {{ color: var(--text) !important; }}
button[data-variant="segmented_control"][aria-checked="true"] {{
  background: var(--blue) !important; border: 1px solid var(--blue) !important; }}
button[data-variant="segmented_control"][aria-checked="true"] * {{ color: #ffffff !important; }}
[data-baseweb="tab-list"] button p {{ color: var(--muted) !important; }}
[data-baseweb="tab-list"] button[aria-selected="true"] p {{ color: var(--text) !important; }}
[data-testid="stExpander"] details {{ background: var(--surface) !important;
  border-color: var(--border) !important; }}
[data-testid="stExpander"] summary * {{ color: var(--text) !important; }}
[data-testid="stExpander"] summary, [data-testid="stExpander"] details[open] > summary {{
  background: var(--surface) !important; }}
[data-testid="stExpander"] details[open] > summary,
[data-testid="stExpander"] summary:hover, [data-testid="stExpander"] summary:focus,
[data-testid="stExpander"] summary:focus-visible, [data-testid="stExpander"] summary:active {{
  background: var(--hover) !important; }}
[data-testid="stSliderThumbValue"], [data-testid="stTickBarMin"],
[data-testid="stTickBarMax"] {{ color: var(--text) !important; }}
.ck-source {{ font-size: 0.82rem; color: var(--muted); display: flex; align-items: center;
  gap: 8px; min-height: 2.4rem; }}
.ck-dot {{ width: 9px; height: 9px; border-radius: 50%; background: var(--ok);
  display: inline-block; flex: none; }}
.ck-kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 14px 18px; }}
.ck-cards {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 1rem; align-items: start;
  margin-bottom: 0.5rem; }}
details.ck-card-open {{ min-width: 0; }}
details.ck-card-open > summary {{ list-style: none; cursor: pointer; }}
details.ck-card-open > summary::-webkit-details-marker {{ display: none; }}
details.ck-card-open > summary .ck-kpi:hover {{ border-color: var(--blue); }}
details.ck-card-open[open] {{ grid-column: 1 / -1; }}
details.ck-card-open .ck-card-body {{ margin-top: 6px; padding: 10px 14px; border: 1px solid var(--border);
  border-radius: 10px; background: var(--surface); font-size: 0.92rem; color: var(--text); }}
details.ck-card-open .ck-card-body p {{ margin: 0 0 8px; }}
.ck-kpi-label {{ color: var(--muted); font-size: 0.85rem; }}
.ck-kpi-value {{ color: var(--text); font-size: 2rem; font-weight: 600; line-height: 1.3; }}
.ck-kpi-sub {{ color: var(--muted); font-size: 0.78rem; }}
.ck-note {{ border-radius: 8px; padding: 12px 16px; margin: 8px 0; font-size: 0.93rem;
  border-left: 5px solid; color: var(--text); }}
.ck-note-ok {{ background: var(--ok-bg); border-color: var(--ok); }}
.ck-note-warn {{ background: var(--warn-bg); border-color: var(--warn); }}
.ck-note-bad {{ background: var(--bad-bg); border-color: var(--bad); }}
.ck-note-info {{ background: var(--info-bg); border-color: var(--blue); }}
.ck-table-wrap {{ overflow-x: auto; border: 1px solid var(--border); border-radius: 8px;
  background: var(--surface); margin: 6px 0 14px; max-height: 560px; overflow-y: auto; }}
table.ck-table {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; }}
table.ck-table th {{ position: sticky; top: 0; background: var(--hover); color: var(--text);
  text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border);
  white-space: nowrap; }}
table.ck-table td {{ padding: 7px 10px; border-bottom: 1px solid var(--grid); color: var(--text);
  vertical-align: top; }}
table.ck-table td.num {{ text-align: right; white-space: nowrap; }}
details.ck-details {{ border: 1px solid var(--border); border-radius: 8px; margin: 6px 0;
  background: var(--surface); }}
details.ck-details > summary {{ padding: 9px 12px; cursor: pointer; color: var(--text);
  font-weight: 500; }}
details.ck-details > summary:hover {{ background: var(--hover); }}
details.ck-details[open] > summary {{ background: var(--hover);
  border-bottom: 1px solid var(--border); }}
details.ck-details .ck-details-body {{ padding: 10px 14px; font-size: 0.92rem; color: var(--text); }}
details.ck-details .ck-details-body p {{ margin: 0 0 8px; }}
details.ck-i {{ margin: 2px 0; }}
details.ck-i > summary {{ list-style: none; cursor: default; padding: 5px 2px; color: var(--text);
  display: flex; align-items: center; gap: 8px; }}
details.ck-i > summary::-webkit-details-marker {{ display: none; }}
details.ck-i .ck-i-icon {{ cursor: pointer; flex: 0 0 auto; width: 16px; height: 16px; line-height: 15px;
  text-align: center; border-radius: 50%; border: 1px solid var(--muted); color: var(--muted);
  font: italic 700 11px Georgia, serif; opacity: 0.7; }}
details.ck-i .ck-i-icon:hover, details.ck-i[open] .ck-i-icon {{ opacity: 1; color: var(--blue);
  border-color: var(--blue); }}
details.ck-i .ck-i-body {{ margin: 2px 0 8px 12px; padding: 8px 12px; font-size: 0.9rem;
  border-left: 2px solid var(--border); color: var(--text); }}
details.ck-i .ck-i-body p {{ margin: 0 0 6px; }}
.ck-sql-step {{ margin: 4px 0 12px; color: var(--text); }}
.ck-code .kw {{ color: var(--blue); font-weight: 600; }}
.ck-code .fn {{ color: var(--blue); }}
.ck-code .str {{ color: var(--ok); }}
.ck-code .num {{ color: var(--warn); }}
.ck-code .tbl {{ font-weight: 600; text-decoration: underline dotted; }}
[id="finding-details"] {{ scroll-margin-top: 70px; }}
.ck-code {{ background: var(--code-bg); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 12px 14px; overflow-x: auto; font-size: 0.8rem; white-space: pre; line-height: 1.5;
  font-family: 'Source Code Pro', Consolas, monospace; }}
</style>"""


def plotly_layout(mode):
    p = PALETTES[mode]
    return dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                font=dict(color=p["text"]), legend=dict(font=dict(color=p["text"])),
                hoverlabel=dict(bgcolor=p["surface"], font=dict(color=p["text"])),
                xaxis=dict(gridcolor=p["grid"], zerolinecolor=p["border"], linecolor=p["border"]),
                yaxis=dict(gridcolor=p["grid"], zerolinecolor=p["border"], linecolor=p["border"]))


def kpi(label, value, sub="", help_text=""):
    tip = f' title="{escape(help_text)}"' if help_text else ""
    mark = " ⓘ" if help_text else ""
    return (f'<div class="ck-kpi"{tip}><div class="ck-kpi-label">{escape(label)}{mark}</div>'
            f'<div class="ck-kpi-value">{escape(value)}</div>'
            f'<div class="ck-kpi-sub">{escape(sub) if sub else "&nbsp;"}</div></div>')


def bolded(text):
    body = escape(text)
    while "**" in body:
        body = body.replace("**", "<b>", 1).replace("**", "</b>", 1)
    return body


def cards(items, explain_last=None):
    """A row of KPI cards. If ``explain_last`` (a list of (kind, text)) is given, the last card
    can be clicked to open its explanation underneath."""
    parts = []
    for i, (label, value, sub) in enumerate(items):
        card = kpi(label, value, sub)
        if explain_last and i == len(items) - 1:
            body = "".join(f"<p>{bolded(text)}</p>" for _, text in explain_last)
            parts.append(f'<details class="ck-card-open"><summary>{kpi(label + " ⓘ", value, sub)}'
                         f'</summary><div class="ck-card-body">{body}</div></details>')
        else:
            parts.append(card)
    return f'<div class="ck-cards">{"".join(parts)}</div>'


def note(kind, text):
    """kind: ok, warn, bad or info. Inline **bold** is supported."""
    body = escape(text)
    while "**" in body:
        body = body.replace("**", "<b>", 1).replace("**", "</b>", 1)
    return f'<div class="ck-note ck-note-{kind}">{body}</div>'


def table(frame, decimals=2):
    """A themed HTML table. Numbers are right-aligned; missing values are blank."""
    head = "".join(f"<th>{escape(str(c))}</th>" for c in frame.columns)
    rows = []
    for values in frame.itertuples(index=False):
        cells = []
        for value in values:
            if value is None or (not isinstance(value, str) and pd.isna(value)):
                cells.append("<td></td>")
            elif isinstance(value, bool):
                cells.append(f"<td>{'Yes' if value else 'No'}</td>")
            elif isinstance(value, (int, float)):
                shown = f"{value:,}" if isinstance(value, int) else f"{value:,.{decimals}f}"
                cells.append(f'<td class="num">{shown}</td>')
            else:
                cells.append(f"<td>{escape(str(value))}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return (f'<div class="ck-table-wrap"><table class="ck-table"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def details(summary, body_html):
    """A collapsible row (used inside an accordion, where Streamlit cannot nest another one)."""
    return (f'<details class="ck-details"><summary>{escape(summary)}</summary>'
            f'<div class="ck-details-body">{body_html}</div></details>')


SQL_KEYWORDS = (
    "WITH SELECT FROM WHERE GROUP BY ORDER HAVING JOIN LEFT RIGHT INNER OUTER ON USING AS AND OR "
    "NOT IN IS NULL CASE WHEN THEN ELSE END OVER PARTITION RANGE BETWEEN PRECEDING FOLLOWING "
    "FILTER QUALIFY DISTINCT LIMIT UNION ALL INTERVAL TIMESTAMP DESC ASC LIKE").split()
_SQL_TOKEN = re.compile(
    r"(?P<str>'[^']*')|(?P<tbl>\b(?:system|sim)\.[a-z_]+(?:\.[a-z_]+)?)|(?P<num>\b\d[\d.e]*\b)"
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9]*)")


def sql(text):
    """The query as a readable, colour-coded block: keywords, tables, numbers and text stand out."""
    keywords = set(SQL_KEYWORDS)

    def mark(m):
        kind, value = m.lastgroup, m.group()
        if kind == "word":
            if value.upper() in keywords:
                return f'<span class="kw">{value}</span>'
            return f'<span class="fn">{value}</span>' if text[m.end():m.end() + 1] == "(" else value
        return f'<span class="{kind}">{value}</span>'

    body = _SQL_TOKEN.sub(mark, escape(text.strip("\n"), quote=False))
    # line breaks as character references: the page is parsed as Markdown, which would otherwise
    # end the block at a blank line or turn indented lines into a different block
    return f'<div class="ck-code">{body.replace(chr(10), "&#10;")}</div>'


def code(text):
    return f'<div class="ck-code">{escape(text).replace(chr(10), "&#10;")}</div>'
