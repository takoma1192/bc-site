#!/usr/bin/env python3
"""Business Central リリース計画CSV -> 日本語サイト(site/index.html) 生成スクリプト

- data/ 内で「ファイル名が辞書順で最後」のCSVを使用 (例: M365_2026-12-16.csv)
- 英語 -> 日本語は無料の機械翻訳 (deep-translator 経由, APIキー不要) を使用
- 翻訳結果は data/translation-cache.json に保存し、変更された文だけ翻訳する
- Business Central の機能名・UI名は英語のまま残す (<strong>/<code>/<a>/<em> と用語集)

環境変数:
  TRANSLATOR   google (既定) / mymemory
  TRANSLATOR_MODE=mock  ネットワークなしで動作確認するためのダミー翻訳
"""
import csv, hashlib, html, json, os, re, sys, time, datetime, glob
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup, NavigableString

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
CACHE_PATH = os.path.join(DATA_DIR, "translation-cache.json")
OUT_DIR = os.path.join(ROOT, "site")
TEMPLATE = os.path.join(ROOT, "template", "index.html")

MODE = os.environ.get("TRANSLATOR_MODE", "live")
ENGINE = os.environ.get("TRANSLATOR", "google").lower()

# ---- 英語のまま残す用語 (機能名・製品名・略語) -------------------------------
GLOSSARY = """Dynamics 365 Business Central|Business Central|Dynamics 365|Microsoft Copilot Studio|Copilot Studio|
Microsoft Copilot|Copilot|Expense Agent|Payables Agent|Sales Order Agent|Expense Management|Expense Manager|
E-Documents|E-Document|Peppol BIS 3|Peppol BIS3|Factur-X|SAF-T|VIES|EUDR|IRIS|FIRE|ACH|EDI|Shopify Connector|Shopify|
Power BI|Power Automate|Power Platform|Dataverse|Microsoft Fabric|Fabric IQ|OneLake|Data Factory|MCP server|MCP Server|MCP|
Azure OpenAI|Tell Me|Page Scripting|Autofill|Auto paste|AI Development Toolkit|ALTool|AL|Visual Studio Code|Word add-in|
Open in Excel|Outlook|Excel|SIFT|PTEs|PTE|Quality Management|Sustainability Management|Supply Chain Management|
Role Center|Planning Worksheet|Subcontracting Worksheet|Feature Management|Declarative Agents|Microsoft 365|GitHub|ISV|ISVs|W1|
Contoso Coffee|Standard Audit File for Tax|European Business Profile|euBP|GTIN|WHT|VAT|API|APIs|JSON|PDF|XML|CSV|CO₂e""".replace("\n", "")
GLOSS_TERMS = sorted({t.strip() for t in GLOSSARY.split("|") if t.strip()}, key=len, reverse=True)
GLOSS_RE = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(t) for t in GLOSS_TERMS) + r")(?![A-Za-z0-9])")

ALLOWED_INLINE = {"strong", "b", "em", "i", "code", "a", "kbd"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"])}
STATUS_JA = {"Launched": "提供開始", "In development": "開発中", "Planned": "計画中"}
PHASE_JA = {"General Availability": "一般提供 (GA)", "Preview": "パブリックプレビュー"}
AREA_ALIAS = {"sustainabilty management": "sustainability management",
              "user experience": "user experiences",
              "financial management": "finance", "electronic documents": "e-documents",
              "service and platform": "governance and administration",
              "adapt faster with power platform": "power platform"}
for _c in ["usa", "iceland", "austria", "norway", "france", "germany", "uk", "australia", "belgium", "italy",
           "denmark", "netherlands", "spain", "switzerland", "canada", "mexico", "sweden", "finland", "poland"]:
    AREA_ALIAS[_c] = "country and regional"

# ---- 翻訳 -------------------------------------------------------------------
_cache = {}
_cache_dirty = False
_stats = {"api": 0, "hit": 0, "fail": 0}


def _load_cache():
    global _cache
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH, encoding="utf-8") as f:
            _cache = json.load(f)


def _save_cache():
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False, indent=0, sort_keys=True)


def _engine_translate(text):
    if MODE == "mock":
        return "【訳】" + text
    from deep_translator import GoogleTranslator, MyMemoryTranslator
    last = None
    for attempt in range(5):
        try:
            if ENGINE == "mymemory":
                out = MyMemoryTranslator(source="en-US", target="ja-JP").translate(text[:480])
            else:
                out = GoogleTranslator(source="en", target="ja").translate(text)
            if out:
                return out
        except Exception as e:  # noqa
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"translate failed: {last}")


def tr_raw(text):
    """プレースホルダ込みの文を翻訳 (キャッシュ付き)。失敗時 None。"""
    global _cache_dirty
    key = hashlib.sha1(text.encode("utf-8")).hexdigest()
    if key in _cache:
        _stats["hit"] += 1
        return _cache[key]
    try:
        out = _engine_translate(text)
    except Exception as e:  # noqa
        _stats["fail"] += 1
        print("WARN", e, "|", text[:60], file=sys.stderr)
        return None
    _stats["api"] += 1
    _cache[key] = out
    _cache_dirty = True
    if MODE != "mock":
        time.sleep(0.25)
    return out


PH_RE = re.compile(r"Z\s*Q\s*(\d+)\s*Z\s*Q", re.I)


def has_letters(s):
    return re.search(r"[A-Za-z]{2,}", s) is not None


def translate_text(text, holders):
    """text 内の ZQnZQ を holders[n] (HTML) に戻して日本語化。"""
    # 用語集をプレースホルダ化
    holders = list(holders)

    def gl(m):
        holders.append(html.escape(m.group(1)))
        return f"ZQ{len(holders) - 1}ZQ"
    text = GLOSS_RE.sub(gl, text)
    if not has_letters(PH_RE.sub("", text)):
        return restore(text, holders)  # 翻訳対象の英文なし
    ja = tr_raw(text)
    if ja is None:
        return None
    found = PH_RE.findall(ja)
    need = PH_RE.findall(text)
    if sorted(found) != sorted(need):
        plain = PH_RE.sub(lambda m: BeautifulSoup(holders[int(m.group(1))], "html.parser").get_text(), text)
        ja = tr_raw(plain)
        if ja is None:
            return None
        return html.escape(ja)
    return restore(ja, holders)


def restore(text, holders):
    out, pos = "", 0
    for m in PH_RE.finditer(text):
        out += html.escape(text[pos:m.start()]) + holders[int(m.group(1))]
        pos = m.end()
    return out + html.escape(text[pos:])


# ---- HTML -> ブロック ---------------------------------------------------------
def open_tag(n):
    if n.name == "a":
        href = n.get("href", "")
        if re.match(r"https?://", href):
            return f'<a href="{html.escape(href, quote=True)}" target="_blank" rel="noopener">'
        return "<span>"
    return f"<{n.name}>"


def close_tag(n):
    return "</span>" if (n.name == "a" and not re.match(r"https?://", n.get("href", ""))) else f"</{n.name}>"


def render_en(node):
    out = ""
    for c in node.children:
        if isinstance(c, NavigableString):
            out += html.escape(str(c).replace("**", ""))
        elif c.name == "br":
            out += "<br>"
        elif c.name in ALLOWED_INLINE:
            out += open_tag(c) + render_en(c) + close_tag(c)
        elif c.name in ("img", "script", "style"):
            continue
        else:
            out += render_en(c)
    return out


def inline_pair(node, solo_strong_ok=True):
    """(en_html, ja_html|None) を返す。<br> で区切って別々に翻訳。"""
    en = render_en(node)
    children = [c for c in node.children if not (isinstance(c, NavigableString) and not str(c).strip()) or True]
    segments, cur_text, cur_hold = [], "", []
    only_strong = (len([c for c in children if not (isinstance(c, NavigableString) and not str(c).strip())]) == 1
                   and any(getattr(c, "name", None) in ("strong", "b") for c in children))
    for idx, c in enumerate(children):
        if isinstance(c, NavigableString):
            cur_text += str(c).replace("**", "")
        elif c.name == "br":
            segments.append((cur_text, cur_hold))
            cur_text, cur_hold = "", []
        elif c.name in ALLOWED_INLINE or c.name not in ("img", "script", "style"):
            nxt = children[idx + 1] if idx + 1 < len(children) else None
            label = (c.name in ("strong", "b") and (
                only_strong or (isinstance(nxt, NavigableString) and re.match(r"\s*:", str(nxt)))))
            if label:
                t = translate_text(c.get_text(), [])
                if t is None:
                    return en, None
                cur_hold.append(f"<strong>{t}</strong>")
            else:
                cur_hold.append(open_tag(c) + render_en(c) + close_tag(c) if c.name in ALLOWED_INLINE else render_en(c))
            cur_text += f"ZQ{len(cur_hold) - 1}ZQ"
    segments.append((cur_text, cur_hold))
    outs = []
    for text, hold in segments:
        m = re.match(r"^(\s*[•・\-]\s*)", text)
        lead = m.group(1) if m else ""
        body = text[len(lead):]
        if not body.strip():
            outs.append(html.escape(text))
            continue
        t = translate_text(body.strip(), hold)
        if t is None:
            return en, None
        outs.append(html.escape(lead) + t)
    return en, "<br>".join(outs)


def blk(node):
    en, ja = inline_pair(node)
    return {"en": en, "ja": ja or en, "jaFailed": ja is None}


def parse_details(raw):
    soup = BeautifulSoup(raw or "", "html.parser")
    blocks = []

    def add_node(el):
        n = getattr(el, "name", None)
        if n is None:
            if str(el).strip():
                tmp = BeautifulSoup(f"<p>{html.escape(str(el).strip())}</p>", "html.parser").p
                blocks.append({"t": "p", **blk(tmp)})
            return
        if n in ("h1", "h2", "h3", "h4", "h5"):
            blocks.append({"t": "h", "lvl": 3 if n in ("h3", "h4", "h5") else 2, **blk(el)})
        elif n in ("ul", "ol"):
            items = [blk(li) for li in el.find_all("li", recursive=False)]
            blocks.append({"t": "list", "ord": n == "ol", "items": items})
        elif n == "table":
            rows = []
            for tr in el.find_all("tr"):
                rows.append([{"th": c.name == "th", **blk(c)} for c in tr.find_all(["th", "td"])])
            blocks.append({"t": "table", "rows": rows})
        elif n == "pre":
            blocks.append({"t": "pre", "text": el.get_text()})
        elif n == "blockquote":
            kind, paras = "note", []
            for p in el.find_all(["p"], recursive=False) or [el]:
                txt = p.get_text()
                m = re.match(r"\s*\[!(NOTE|IMPORTANT|TIP|WARNING|CAUTION)\]\s*", txt, re.I)
                for t_node in list(p.find_all(string=True)):
                    if m and re.match(r"\s*\[!", str(t_node)):
                        t_node.replace_with(re.sub(r"\s*\[!\w+\]\s*", "", str(t_node), count=1))
                if m:
                    kind = m.group(1).lower()
                if p.get_text().strip():
                    paras.append(blk(p))
            blocks.append({"t": "quote", "kind": kind, "paras": paras})
        elif n == "img":
            return
        elif n == "p":
            if not el.get_text().strip():
                return
            blocks.append({"t": "p", **blk(el)})
        else:
            blocks.append({"t": "p", **blk(el)})

    for el in list(soup.children):
        add_node(el)
    return blocks


# ---- CSV -> アイテム ----------------------------------------------------------
def rel(s):
    s = (s or "").strip()
    m = re.match(r"([A-Za-z]+) CY(\d{4})", s)
    if not m or m.group(1) not in MONTHS:
        return None
    mo, y = MONTHS[m.group(1)], int(m.group(2))
    return {"en": s, "ja": f"{y}年{mo}月", "key": y * 100 + mo}


def split_title(desc):
    d = re.sub(r"^Dynamics 365 Business Central:\s*", "", desc or "").strip()
    if " - " in d:
        area, title = d.split(" - ", 1)
    else:
        area, title = "Other", d
    title = re.sub(r"^\[(\w+)\]\s*", r"[\1] ", title)
    return area.strip(), title.strip()


def pick_csv():
    files = sorted(glob.glob(os.path.join(DATA_DIR, "*.csv")))
    if not files:
        sys.exit("data/ にCSVがありません")
    return files[-1]


def main():
    _load_cache()
    path = pick_csv()
    print("CSV:", os.path.basename(path))
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("Feature ID")]
    area_names = {}
    for r in rows:  # 分野名の表記ゆれを統一 (最初に出た表記を採用)
        a, _t = split_title(r["Description"])
        k = AREA_ALIAS.get(re.sub(r"\s+", " ", a.lower().replace("&", "and")), re.sub(r"\s+", " ", a.lower().replace("&", "and")))
        area_names.setdefault(k, re.sub(r"\s+", " ", a.replace("&", "and")))

    area_names.update({"sustainability management": "Sustainability Management", "user experiences": "User experiences",
                       "country and regional": "Country and regional", "finance": "Finance",
                       "e-documents": "E-Documents", "power platform": "Power Platform",
                       "governance and administration": "Governance and administration"})

    def make(r):
        area, title = split_title(r["Description"])
        k = re.sub(r"\s+", " ", area.lower().replace("&", "and"))
        disp = area_names[AREA_ALIAS.get(k, k)]
        _, ja_title = inline_pair(BeautifulSoup(f"<p>{html.escape(title)}</p>", "html.parser").p)
        title_en = html.escape(title)
        status = (r.get("Status") or "").strip()
        phases = [p.strip() for p in (r.get("Tags - Release phase") or "").split(",") if p.strip()]
        return {
            "id": r["Feature ID"],
            "area": disp,
            "title": {"en": title, "ja": BeautifulSoup(ja_title or title_en, "html.parser").get_text()},
            "status": status, "statusJa": STATUS_JA.get(status, status or "不明（CSV欠損）"),
            "phases": [PHASE_JA.get(p, p) for p in phases],
            "platform": [p.strip() for p in (r.get("Tags - Platform") or "").split(",") if p.strip()],
            "added": r.get("Added to Roadmap") or "", "modified": r.get("Last Modified") or "",
            "preview": rel(r.get("Preview")), "release": rel(r.get("Release")),
            "link": (r.get("More Info") or "").strip(),
            "blocks": parse_details(r.get("Details")),
        }

    with ThreadPoolExecutor(max_workers=1 if MODE == "mock" else 4) as ex:
        items = list(ex.map(make, rows))
    if _cache_dirty:
        _save_cache()
    total_calls = _stats["api"] + _stats["fail"]
    print("translation:", _stats)
    if total_calls and _stats["fail"] / total_calls > 0.2:
        sys.exit("翻訳の失敗率が高いため中断しました (古いサイトを残します)")

    m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(path))
    latest_mod = max((i["modified"] for i in items if i["modified"]), default="")
    meta = {"source": os.path.basename(path), "csvDate": m.group(1) if m else "",
            "latestModified": latest_mod, "count": len(items),
            "builtAt": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M JST"),
            "engine": "mock" if MODE == "mock" else ("MyMemory" if ENGINE == "mymemory" else "Google翻訳")}
    payload = json.dumps({"meta": meta, "items": items}, ensure_ascii=False).replace("</", "<\\/")
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(tpl.replace("/*__DATA__*/null", payload))
    open(os.path.join(OUT_DIR, ".nojekyll"), "w").close()
    print("OK", len(items), "items ->", OUT_DIR)


if __name__ == "__main__":
    main()
