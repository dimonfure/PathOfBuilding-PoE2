"""Write the local translated guide HTML."""

from __future__ import annotations

from html import escape
from pathlib import Path

PAGE = """<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ font-family: "Segoe UI", sans-serif; max-width: 920px; margin: 0 auto; padding: 20px; background: #121212; color: #ececec; line-height: 1.5; }}
a {{ color: #e0c070; }}
img {{ max-width: 100%; height: auto; }}
.guide-meta {{ color: #b0b0b0; font-size: 14px; margin-bottom: 18px; }}
.l10n-term {{ border-bottom: 1px dotted #c9a227; cursor: help; }}
</style>
</head>
<body>
<header class="guide-meta">
  <div>{title}</div>
  <div>{site} · {updated}</div>
  <div>{what_changed}</div>
  <div>{pob}</div>
</header>
{content}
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
        pob_bits.append(f'<a href="{escape(pob_url, quote=True)}">{label}</a>')
    if pob_code:
        pob_bits.append("PoB code saved in meta.json" if english else "Код PoB сохранён в meta.json")
    html = PAGE.format(
        lang="en" if english else "ru",
        title=escape(title or ("Guide" if english else "Гайд")),
        site=escape(site or ""),
        updated=escape(updated or ("unknown date" if english else "дата неизвестна")),
        what_changed=escape(what_changed or ""),
        pob=" · ".join(pob_bits),
        content=content_html,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
