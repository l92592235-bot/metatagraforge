"""
MetaTagForge — Bulk SEO Meta Title & Description Generator + Google Truncation Validator
==========================================================================================

A single-file Micro-SaaS MVP built with Flask + TailwindCSS (CDN).

THE PROBLEM (found via market research on Reddit — r/DigitalMarketing, r/marketing):
    Digital marketers and SEOs repeatedly complain about manually writing, formatting,
    and character/pixel-checking meta titles & descriptions for dozens or hundreds of
    pages — copy/paste, count characters, guess if Google will truncate it, and check
    for duplicates across the whole site. It's tedious, error-prone, and there's no
    small focused tool for it (only bloated $99+/mo all-in-one SEO suites).

THE PRODUCT:
    MetaTagForge lets a marketer paste a bulk list of pages (URL + target keyword +
    optional brand), apply a reusable title/description TEMPLATE with placeholders,
    and instantly get:
      - Generated titles & descriptions for every row
      - Real character counts AND estimated Google SERP pixel widths
      - Automatic truncation warnings (title > ~580px / description > ~920px)
      - Duplicate title/description detection across the whole batch
      - A live Google SERP snippet preview for any row
      - One-click CSV export ready to hand to a developer or CMS

    Sold as a $29 lifetime deal: no subscription, no external AI API costs (the whole
    engine is deterministic template + pixel-width math), so it is cheap to host and
    100% margin after the one-time sale.

RUN:
    pip install flask
    python app.py
    -> open http://127.0.0.1:5000
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import List, Dict

from flask import Flask, request, jsonify, Response, render_template_string

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Pixel-width estimation engine
# ---------------------------------------------------------------------------
# Google renders SERP titles/descriptions in a proportional font (roughly Arial
# at ~13-16px depending on device). We approximate per-character pixel widths
# for a 13px Arial-like font, which is the standard approach used by most
# "SERP preview" tools. This lets us flag truncation without calling any
# external API.

_CHAR_WIDTHS: Dict[str, float] = {
    " ": 3.5, "!": 3.5, '"': 4.7, "#": 7.5, "$": 6.5, "%": 10.5, "&": 8.5,
    "'": 2.5, "(": 4.5, ")": 4.5, "*": 5.0, "+": 7.0, ",": 3.5, "-": 4.0,
    ".": 3.5, "/": 4.0, "0": 6.5, "1": 6.5, "2": 6.5, "3": 6.5, "4": 6.5,
    "5": 6.5, "6": 6.5, "7": 6.5, "8": 6.5, "9": 6.5, ":": 3.5, ";": 3.5,
    "<": 7.0, "=": 7.0, ">": 7.0, "?": 6.0, "@": 11.5,
    "a": 6.5, "b": 6.5, "c": 6.0, "d": 6.5, "e": 6.5, "f": 3.7, "g": 6.5,
    "h": 6.5, "i": 2.7, "j": 2.7, "k": 6.0, "l": 2.7, "m": 10.0, "n": 6.5,
    "o": 6.5, "p": 6.5, "q": 6.5, "r": 4.3, "s": 5.7, "t": 4.0, "u": 6.5,
    "v": 5.7, "w": 8.7, "x": 5.7, "y": 5.7, "z": 5.5,
    "A": 8.3, "B": 8.3, "C": 8.7, "D": 9.0, "E": 7.8, "F": 7.2, "G": 9.2,
    "H": 8.9, "I": 3.7, "J": 5.3, "K": 8.3, "L": 6.9, "M": 10.5, "N": 8.9,
    "O": 9.3, "P": 7.8, "Q": 9.3, "R": 8.5, "S": 7.8, "T": 7.3, "U": 8.7,
    "V": 8.2, "W": 11.5, "X": 8.0, "Y": 7.7, "Z": 7.5,
    "[": 4.5, "]": 4.5, "^": 6.0, "_": 6.0, "`": 5.0, "{": 4.7, "}": 4.7,
    "~": 7.0,
}
_DEFAULT_CHAR_WIDTH = 6.5

TITLE_PIXEL_LIMIT = 580          # ~ safe width before Google truncates a title
DESCRIPTION_PIXEL_LIMIT = 920    # ~ safe width before Google truncates a description
TITLE_CHAR_SOFT_LIMIT = 60
DESCRIPTION_CHAR_SOFT_LIMIT = 155


def pixel_width(text: str) -> float:
    """Estimate the rendered pixel width of `text` in a Google SERP snippet."""
    return round(sum(_CHAR_WIDTHS.get(ch, _DEFAULT_CHAR_WIDTH) for ch in text), 1)


# ---------------------------------------------------------------------------
# Template rendering
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def render_template(template: str, row: Dict[str, str]) -> str:
    """Fill {placeholders} in `template` using values from `row` (case-insensitive
    keys). Unknown placeholders are left blank rather than raising, since this is
    a best-effort bulk-generation tool."""

    def _sub(match: "re.Match[str]") -> str:
        key = match.group(1).lower()
        return str(row.get(key, "")).strip()

    text = _PLACEHOLDER_RE.sub(_sub, template or "")
    # Collapse accidental double spaces left by empty placeholders.
    text = re.sub(r"\s{2,}", " ", text).strip(" -|")
    return text.strip()


@dataclass
class RowResult:
    url: str
    keyword: str
    brand: str
    title: str
    description: str
    title_chars: int
    title_px: float
    title_truncated: bool
    desc_chars: int
    desc_px: float
    desc_truncated: bool
    duplicate_title: bool = False
    duplicate_description: bool = False


def process_rows(rows: List[Dict[str, str]], title_tpl: str, desc_tpl: str) -> List[RowResult]:
    results: List[RowResult] = []
    for r in rows:
        clean_row = {
            "url": (r.get("url") or "").strip(),
            "keyword": (r.get("keyword") or "").strip(),
            "brand": (r.get("brand") or "").strip(),
        }
        title = render_template(title_tpl, clean_row)
        desc = render_template(desc_tpl, clean_row)
        t_px = pixel_width(title)
        d_px = pixel_width(desc)
        results.append(
            RowResult(
                url=clean_row["url"],
                keyword=clean_row["keyword"],
                brand=clean_row["brand"],
                title=title,
                description=desc,
                title_chars=len(title),
                title_px=t_px,
                title_truncated=t_px > TITLE_PIXEL_LIMIT or len(title) > TITLE_CHAR_SOFT_LIMIT,
                desc_chars=len(desc),
                desc_px=d_px,
                desc_truncated=d_px > DESCRIPTION_PIXEL_LIMIT or len(desc) > DESCRIPTION_CHAR_SOFT_LIMIT,
            )
        )

    # Duplicate detection across the whole batch (case-insensitive).
    title_counts: Dict[str, int] = {}
    desc_counts: Dict[str, int] = {}
    for r in results:
        tk = r.title.lower()
        dk = r.description.lower()
        if tk:
            title_counts[tk] = title_counts.get(tk, 0) + 1
        if dk:
            desc_counts[dk] = desc_counts.get(dk, 0) + 1
    for r in results:
        r.duplicate_title = bool(r.title) and title_counts.get(r.title.lower(), 0) > 1
        r.duplicate_description = bool(r.description) and desc_counts.get(r.description.lower(), 0) > 1

    return results


def parse_bulk_text(raw: str) -> List[Dict[str, str]]:
    """Parse a textarea of lines like: url, keyword, brand  (comma or tab separated)."""
    rows: List[Dict[str, str]] = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"\t|,", line)]
        while len(parts) < 3:
            parts.append("")
        rows.append({"url": parts[0], "keyword": parts[1], "brand": parts[2]})
    return rows


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/api/generate", methods=["POST"])
def api_generate():
    payload = request.get_json(force=True, silent=True) or {}
    raw_text = payload.get("bulk_text", "")
    title_tpl = payload.get("title_template", "{keyword} | {brand}")
    desc_tpl = payload.get("description_template", "Learn about {keyword} at {brand}. Get expert insights today.")

    rows = parse_bulk_text(raw_text)
    if not rows:
        return jsonify({"error": "No valid rows found. Add at least one line: url, keyword, brand"}), 400

    results = process_rows(rows, title_tpl, desc_tpl)
    return jsonify({
        "count": len(results),
        "rows": [r.__dict__ for r in results],
        "limits": {
            "title_pixel_limit": TITLE_PIXEL_LIMIT,
            "description_pixel_limit": DESCRIPTION_PIXEL_LIMIT,
            "title_char_soft_limit": TITLE_CHAR_SOFT_LIMIT,
            "description_char_soft_limit": DESCRIPTION_CHAR_SOFT_LIMIT,
        },
    })


@app.route("/api/export", methods=["POST"])
def api_export():
    payload = request.get_json(force=True, silent=True) or {}
    rows = payload.get("rows", [])

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "URL", "Keyword", "Brand", "Meta Title", "Title Chars", "Title Px",
        "Title Truncated?", "Duplicate Title?", "Meta Description", "Desc Chars",
        "Desc Px", "Desc Truncated?", "Duplicate Description?",
    ])
    for r in rows:
        writer.writerow([
            r.get("url", ""), r.get("keyword", ""), r.get("brand", ""),
            r.get("title", ""), r.get("title_chars", ""), r.get("title_px", ""),
            "YES" if r.get("title_truncated") else "no",
            "YES" if r.get("duplicate_title") else "no",
            r.get("description", ""), r.get("desc_chars", ""), r.get("desc_px", ""),
            "YES" if r.get("desc_truncated") else "no",
            "YES" if r.get("duplicate_description") else "no",
        ])

    csv_data = buffer.getvalue()
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=metatagforge_export.csv"},
    )


@app.route("/")
def index():
    return render_template_string(INDEX_HTML)


# ---------------------------------------------------------------------------
# Frontend (single-file, TailwindCSS via CDN, vanilla JS)
# ---------------------------------------------------------------------------

INDEX_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>MetaTagForge — Bulk Meta Title &amp; Description Generator</title>
<script src="https://cdn.tailwindcss.com"></script>
<style>
  body { font-family: 'Helvetica Neue', Arial, sans-serif; }
  .serp-title { color: #1a0dab; font-size: 20px; line-height: 1.3; }
  .serp-url { color: #006621; font-size: 14px; }
  .serp-desc { color: #4d5156; font-size: 14px; }
  ::-webkit-scrollbar { height: 8px; width: 8px; }
  ::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 4px; }
</style>
</head>
<body class="bg-slate-50 text-slate-800">

<header class="bg-white border-b border-slate-200">
  <div class="max-w-6xl mx-auto px-6 py-4 flex items-center justify-between">
    <div class="flex items-center gap-2">
      <div class="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center text-white font-bold">M</div>
      <span class="font-semibold text-lg">MetaTagForge</span>
    </div>
    <div class="text-sm text-slate-500">Bulk meta title &amp; description generator + Google truncation checker</div>
  </div>
</header>

<main class="max-w-6xl mx-auto px-6 py-8 space-y-8">

  <!-- Intro -->
  <section class="bg-indigo-600 text-white rounded-2xl p-6 shadow-sm">
    <h1 class="text-2xl font-bold mb-1">Stop hand-formatting meta tags one page at a time.</h1>
    <p class="text-indigo-100">Paste your page list, set a template once, and generate perfectly-sized, duplicate-free
      titles &amp; descriptions for your whole site in seconds.</p>
  </section>

  <!-- Templates -->
  <section class="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm">
    <h2 class="font-semibold text-lg mb-3">1. Set your templates</h2>
    <p class="text-sm text-slate-500 mb-4">Use placeholders <code class="bg-slate-100 px-1 rounded">{url}</code>,
      <code class="bg-slate-100 px-1 rounded">{keyword}</code>, <code class="bg-slate-100 px-1 rounded">{brand}</code>.</p>
    <div class="grid md:grid-cols-2 gap-4">
      <div>
        <label class="text-sm font-medium text-slate-600">Title template</label>
        <input id="titleTpl" type="text" value="{keyword} | {brand}"
          class="mt-1 w-full border border-slate-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
      </div>
      <div>
        <label class="text-sm font-medium text-slate-600">Description template</label>
        <input id="descTpl" type="text" value="Learn about {keyword} at {brand}. Get expert insights today."
          class="mt-1 w-full border border-slate-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" />
      </div>
    </div>
  </section>

  <!-- Bulk input -->
  <section class="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm">
    <h2 class="font-semibold text-lg mb-3">2. Paste your pages</h2>
    <p class="text-sm text-slate-500 mb-4">One page per line: <code class="bg-slate-100 px-1 rounded">url, keyword, brand</code></p>
    <textarea id="bulkText" rows="6"
      class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
      placeholder="/pages/running-shoes, best running shoes, TrailBlaze&#10;/pages/hiking-boots, hiking boots for women, TrailBlaze"></textarea>
    <div class="flex gap-3 mt-4">
      <button id="generateBtn"
        class="bg-indigo-600 hover:bg-indigo-700 text-white font-medium px-5 py-2 rounded-lg text-sm transition">
        Generate meta tags
      </button>
      <button id="exportBtn" disabled
        class="bg-slate-100 text-slate-400 font-medium px-5 py-2 rounded-lg text-sm cursor-not-allowed transition">
        Export CSV
      </button>
      <span id="statusMsg" class="text-sm text-red-500 self-center"></span>
    </div>
  </section>

  <!-- Results -->
  <section id="resultsSection" class="hidden bg-white rounded-2xl border border-slate-200 p-6 shadow-sm">
    <div class="flex items-center justify-between mb-4">
      <h2 class="font-semibold text-lg">3. Review &amp; preview</h2>
      <span id="countBadge" class="text-xs bg-slate-100 text-slate-600 px-2 py-1 rounded-full"></span>
    </div>

    <div class="grid lg:grid-cols-2 gap-6">
      <div class="overflow-x-auto">
        <table class="w-full text-sm border-collapse">
          <thead>
            <tr class="text-left text-slate-500 border-b border-slate-200">
              <th class="py-2 pr-3">URL</th>
              <th class="py-2 pr-3">Title</th>
              <th class="py-2 pr-3">Desc</th>
              <th class="py-2 pr-3">Flags</th>
            </tr>
          </thead>
          <tbody id="resultsBody"></tbody>
        </table>
      </div>

      <div>
        <h3 class="text-sm font-medium text-slate-500 mb-2">Google SERP Preview</h3>
        <div id="serpPreview" class="border border-slate-200 rounded-xl p-4 bg-white">
          <div class="text-slate-400 text-sm">Click a row to preview it here.</div>
        </div>
        <div class="grid grid-cols-2 gap-3 mt-4 text-xs">
          <div class="border border-slate-200 rounded-lg p-3">
            <div class="font-medium text-slate-600">Title</div>
            <div id="titleStats" class="text-slate-500 mt-1">—</div>
          </div>
          <div class="border border-slate-200 rounded-lg p-3">
            <div class="font-medium text-slate-600">Description</div>
            <div id="descStats" class="text-slate-500 mt-1">—</div>
          </div>
        </div>
      </div>
    </div>
  </section>

</main>

<footer class="max-w-6xl mx-auto px-6 pb-10 text-center text-xs text-slate-400">
  MetaTagForge — $29 lifetime deal. No subscriptions. No AI API costs. Just faster SEO.
</footer>

<script>
let lastRows = [];

function escapeHtml(str) {
  const div = document.createElement('div');
  div.innerText = str ?? '';
  return div.innerHTML;
}

function renderSerp(row) {
  const preview = document.getElementById('serpPreview');
  preview.innerHTML = `
    <div class="serp-url">${escapeHtml(row.url || 'https://example.com/page')}</div>
    <div class="serp-title">${escapeHtml(row.title)}</div>
    <div class="serp-desc">${escapeHtml(row.description)}</div>
  `;
  document.getElementById('titleStats').innerText =
    `${row.title_chars} chars • ${row.title_px}px` + (row.title_truncated ? ' • ⚠ likely truncated' : ' • OK');
  document.getElementById('descStats').innerText =
    `${row.desc_chars} chars • ${row.desc_px}px` + (row.desc_truncated ? ' • ⚠ likely truncated' : ' • OK');
}

function renderResults(data) {
  lastRows = data.rows;
  const body = document.getElementById('resultsBody');
  body.innerHTML = '';
  data.rows.forEach((row, idx) => {
    const flags = [];
    if (row.title_truncated) flags.push('<span class="text-amber-600">Title too long</span>');
    if (row.desc_truncated) flags.push('<span class="text-amber-600">Desc too long</span>');
    if (row.duplicate_title) flags.push('<span class="text-red-600">Dup title</span>');
    if (row.duplicate_description) flags.push('<span class="text-red-600">Dup desc</span>');

    const tr = document.createElement('tr');
    tr.className = 'border-b border-slate-100 hover:bg-slate-50 cursor-pointer';
    tr.innerHTML = `
      <td class="py-2 pr-3 align-top text-slate-600 max-w-[160px] truncate">${escapeHtml(row.url)}</td>
      <td class="py-2 pr-3 align-top max-w-[220px]">${escapeHtml(row.title)}</td>
      <td class="py-2 pr-3 align-top max-w-[260px] truncate">${escapeHtml(row.description)}</td>
      <td class="py-2 pr-3 align-top text-xs space-x-1">${flags.join(' ') || '<span class="text-emerald-600">OK</span>'}</td>
    `;
    tr.addEventListener('click', () => renderSerp(row));
    body.appendChild(tr);
    if (idx === 0) renderSerp(row);
  });

  document.getElementById('countBadge').innerText = `${data.count} page${data.count === 1 ? '' : 's'}`;
  document.getElementById('resultsSection').classList.remove('hidden');

  const exportBtn = document.getElementById('exportBtn');
  exportBtn.disabled = false;
  exportBtn.className = 'bg-emerald-600 hover:bg-emerald-700 text-white font-medium px-5 py-2 rounded-lg text-sm transition';
}

document.getElementById('generateBtn').addEventListener('click', async () => {
  const statusMsg = document.getElementById('statusMsg');
  statusMsg.innerText = '';
  const payload = {
    bulk_text: document.getElementById('bulkText').value,
    title_template: document.getElementById('titleTpl').value,
    description_template: document.getElementById('descTpl').value,
  };
  try {
    const res = await fetch('/api/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      statusMsg.innerText = data.error || 'Something went wrong.';
      return;
    }
    renderResults(data);
  } catch (err) {
    statusMsg.innerText = 'Network error. Please try again.';
  }
});

document.getElementById('exportBtn').addEventListener('click', async () => {
  if (!lastRows.length) return;
  const res = await fetch('/api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rows: lastRows }),
  });
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'metatagforge_export.csv';
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
});
</script>

</body>
</html>
"""


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
