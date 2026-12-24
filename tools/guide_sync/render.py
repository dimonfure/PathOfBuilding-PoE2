"""Write the local translated guide HTML."""

from __future__ import annotations

from html import escape
from pathlib import Path

from htmlguide import extract_toc

PAGE = """<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{
  --bg: #0e0c0a;
  --panel: #1a1612;
  --card: #221c16;
  --line: #3a3026;
  --text: #efe6d6;
  --muted: #b7aa96;
  --gold: #d4b06a;
  --gold-2: #f0d59a;
  --btn: #3a2d1c;
  --btn-hover: #534228;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0 auto;
  max-width: 980px;
  padding: 24px 20px 48px;
  background: var(--bg);
  color: var(--text);
  font: 16px/1.55 "Segoe UI", "Noto Sans", sans-serif;
}}
a {{ color: var(--gold-2); }}
img {{ max-width: 100%; height: auto; vertical-align: middle; }}
h1, h2, h3, h4 {{ color: var(--gold-2); font-weight: 650; line-height: 1.25; }}
.guide-meta, .toc, .card, details, .tab-panel {{
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
}}
.guide-meta {{ padding: 14px 16px; margin-bottom: 16px; color: var(--muted); }}
.guide-meta strong {{ color: var(--text); }}
.toc {{ padding: 12px 16px; margin-bottom: 18px; }}
.toc ol {{ margin: 8px 0 0 18px; padding: 0; }}
.toc a {{ text-decoration: none; }}
article, .guide-article {{ display: block; }}
p, li, td, th, blockquote {{ color: var(--text); }}
.card, .tab-panel, details {{ padding: 12px 14px; margin: 10px 0; background: var(--card); }}
.l10n-term {{ border-bottom: 1px dotted var(--gold); cursor: help; }}
button, .tab-btn, .pob-btn {{
  appearance: none;
  background: var(--btn);
  color: var(--gold-2);
  border: 1px solid var(--gold);
  border-radius: 8px;
  padding: 6px 12px;
  cursor: pointer;
  font: inherit;
}}
button:hover, .tab-btn:hover, .pob-btn:hover {{ background: var(--btn-hover); }}
.tab-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 14px; }}
.tab-btn.active {{ background: #5a4524; color: #fff4d6; }}
.tab-panel[hidden] {{ display: none; }}
.skill-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: stretch;
  margin: 8px 0 14px;
}}
.skill-step {{
  display: flex;
  gap: 8px;
  align-items: flex-start;
  background: #2a221a;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px;
  min-width: 140px;
  max-width: 100%;
}}
.step-n {{
  flex: 0 0 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--gold);
  color: #1a140c;
  font-weight: 700;
  text-align: center;
  line-height: 22px;
}}
.gem-chip {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 2px 4px 2px 0;
  padding: 2px 8px;
  border-radius: 999px;
  background: #33291f;
  border: 1px solid var(--line);
}}
.gem-chip img, .guide-images img {{ width: 32px; height: 32px; object-fit: contain; }}
.step-note {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
details summary {{ cursor: pointer; color: var(--gold-2); font-weight: 600; }}
.acc-body {{ margin-top: 8px; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 1px solid var(--line); padding: 6px 8px; }}
</style>
</head>
<body>
<header class="guide-meta">
  <div><strong>{title}</strong></div>
  <div>{site} · {updated}</div>
  <div>{what_changed}</div>
  <div>{pob}</div>
</header>
{toc}
{content}
<script>
(function () {{
  var buttons = document.querySelectorAll(".tab-btn");
  function show(id) {{
    document.querySelectorAll(".tab-panel").forEach(function (panel) {{
      panel.hidden = panel.id !== id;
    }});
    buttons.forEach(function (btn) {{
      var on = btn.getAttribute("data-tab") === id;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    }});
  }}
  buttons.forEach(function (btn) {{
    btn.addEventListener("click", function () {{ show(btn.getAttribute("data-tab")); }});
  }});
}})();
</script>
</body>
</html>
"""


def write_guide_html(
    path: Path,
    *,
    title: str,
    site: str,
    updated: str | None,
    what_changed: str,
    pob_url: str | None,
    pob_code: str | None,
    content_html: str,
    lang: str = "ru",
) -> None:
    english = lang == "en"
    pob_bits = []
    if pob_url:
        label = "Import build" if english else "Импорт билда"
        pob_bits.append(f'<a class="pob-btn" href="{escape(pob_url, quote=True)}">{label}</a>')
    if pob_code:
        pob_bits.append("PoB code saved in meta.json" if english else "Код PoB сохранён в meta.json")
    content_html, toc_items = extract_toc(content_html)
    toc_html = ""
    if toc_items:
        heading = "Contents" if english else "Содержание"
        links = "".join(
            f'<li><a href="#{escape(slug, quote=True)}">{escape(label)}</a></li>'
            for slug, label in toc_items
        )
        toc_html = f'<nav class="toc"><strong>{heading}</strong><ol>{links}</ol></nav>'
    html = PAGE.format(
        lang="en" if english else "ru",
        title=escape(title or ("Guide" if english else "Гайд")),
        site=escape(site or ""),
        updated=escape(updated or ("unknown date" if english else "дата неизвестна")),
        what_changed=escape(what_changed or ""),
        pob=" · ".join(pob_bits),
        toc=toc_html,
        content=content_html,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
