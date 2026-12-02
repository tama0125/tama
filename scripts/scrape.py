#!/usr/bin/env python3
"""ヨミドクター連載「Dr.高野の『腫瘍内科医になんでも聞いてみよう』」の記事一覧を収集する。

GitHub Actions から毎日実行され、site/data/articles.json を更新する。
標準ライブラリのみで動く。

収集の流れ
  1. 連載ページ候補 (config.json の listing_urls) と、ヨミドクター内の案内ページ
     (discovery_urls) から「高野」「腫瘍内科医になんでも…」を含むリンクを探して
     連載一覧ページを見つける。一覧ページのページ送りもたどる。
  2. 一覧ページに載っている記事、seed_urls.txt の記事、前回までに見つけた記事を起点に、
     記事ページを1本ずつ読み、タイトル・公開日・概要を取り出す。
  3. 連載の記事と確認できたページに載っている別の記事リンクもたどり (前後の回、関連記事)、
     一覧ページに出てこない古い回も拾う。
  4. 既存データとマージして保存。取得に失敗しても既存データは消さない。
"""
from __future__ import annotations

import datetime as dt
import gzip
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "scripts" / "config.json"
SEED_PATH = ROOT / "scripts" / "seed_urls.txt"
EXCLUDE_PATH = ROOT / "scripts" / "exclude_urls.txt"
REPORT_PATH = ROOT / "scripts" / "last_run_report.md"
OUT_PATH = ROOT / "site" / "data" / "articles.json"

JST = dt.timezone(dt.timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; takano-column-index/1.0; personal reading list)"

ARTICLE_RE = re.compile(
    r"^https?://(?:www\.yomiuri\.co\.jp/yomidr|yomidr\.yomiuri\.co\.jp)/article/(\d{8})-([A-Za-z0-9]+)/?"
)
ALLOWED_HOSTS = {"www.yomiuri.co.jp", "yomidr.yomiuri.co.jp"}
PAGER_TEXT = re.compile(r"^(次へ|次のページ|次|もっと見る|さらに表示|»|›|>|\d{1,3})$")
# タイトル・概要から自動でつけるタグ
TAG_RULES: list[tuple[str, list[str]]] = [
    ("薬物療法", ["抗がん剤", "抗がん薬", "抗癌剤", "化学療法", "薬物療法", "ホルモン療法", "内分泌療法", "分子標的"]),
    ("免疫療法", ["免疫療法", "免疫チェックポイント", "オプジーボ", "キイトルーダ", "免疫"]),
    ("副作用", ["副作用", "脱毛", "しびれ", "吐き気", "倦怠感", "有害事象"]),
    ("エビデンス", ["エビデンス", "臨床試験", "治験", "標準治療", "ガイドライン", "統計", "論文", "科学的"]),
    ("情報との向き合い方", ["代替療法", "民間療法", "怪しい", "ネット", "情報", "うわさ", "噂", "サプリ", "ニセ", "自由診療"]),
    ("心と希望", ["心の", "心が", "こころ", "不安", "気持ち", "希望", "生きる", "悩み", "幸せ", "つらい", "怖", "前向き", "納得"]),
    ("家族・まわりの人", ["家族", "親", "子ども", "子供", "夫", "妻", "友人", "遺族"]),
    ("緩和ケア", ["緩和", "痛み", "終末期", "ホスピス", "最期", "看取り", "在宅"]),
    ("医師との対話", ["主治医", "セカンドオピニオン", "対話", "説明", "インフォームド", "相性", "医師との", "医師に"]),
    ("暮らし・仕事", ["仕事", "働", "生活", "食事", "運動", "お金", "費用", "医療費", "旅行"]),
    ("検診・予防", ["検診", "予防", "早期発見", "リスク"]),
    ("遺伝・ゲノム", ["遺伝", "ゲノム", "BRCA", "遺伝子"]),
    ("乳がん", ["乳がん", "乳癌", "乳房"]),
    ("肺がん", ["肺がん", "肺癌"]),
    ("消化器のがん", ["大腸がん", "胃がん", "食道がん", "膵臓がん", "膵がん", "肝臓がん", "胆道"]),
    ("婦人科・泌尿器のがん", ["卵巣がん", "子宮", "前立腺", "膀胱", "腎臓がん"]),
    ("血液のがん", ["白血病", "リンパ腫", "骨髄腫"]),
    ("新型コロナ", ["コロナ", "ワクチン"]),
    ("腫瘍内科とは", ["腫瘍内科"]),
]


# ---------------------------------------------------------------------------
# HTTP


def fetch(url: str, timeout: int = 30) -> tuple[str, str]:
    """(最終URL, 本文) を返す。失敗時は例外。"""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ja,en;q=0.5",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        raw = res.read()
        if res.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        charset = res.headers.get_content_charset() or "utf-8"
        return res.geturl(), raw.decode(charset, errors="replace")


# ---------------------------------------------------------------------------
# HTML 解析


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.links: list[tuple[str, str]] = []  # (href, text)
        self.title = ""
        self.h1 = ""
        self.times: list[str] = []
        self.jsonld: list[str] = []
        self.canonical = ""
        self.article_text: list[str] = []
        self._in_title = self._in_h1 = self._in_jsonld = False
        self._a_href: str | None = None
        self._a_text: list[str] = []
        self._article_depth = 0
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and "content" in a and key not in self.meta:
                self.meta[key] = a["content"]
        elif tag == "link" and "canonical" in a.get("rel", "").lower():
            self.canonical = a.get("href", "")
        elif tag == "title":
            self._in_title = True
        elif tag == "h1":
            self._in_h1 = True
        elif tag == "time" and a.get("datetime"):
            self.times.append(a["datetime"])
        elif tag == "script" and "ld+json" in a.get("type", ""):
            self._in_jsonld = True
            self.jsonld.append("")
        elif tag in ("script", "style", "noscript"):
            self._skip_depth += 1
        elif tag == "a":
            self._a_href = a.get("href")
            self._a_text = []
        if tag == "article":
            self._article_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "h1":
            self._in_h1 = False
        elif tag == "script" and self._in_jsonld:
            self._in_jsonld = False
        elif tag in ("script", "style", "noscript") and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "a" and self._a_href is not None:
            self.links.append((self._a_href, " ".join("".join(self._a_text).split())))
            self._a_href = None
        elif tag == "article" and self._article_depth:
            self._article_depth -= 1

    def handle_data(self, data):
        if self._in_jsonld:
            self.jsonld[-1] += data
            return
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
        if self._in_h1:
            self.h1 += data
        if self._a_href is not None:
            self._a_text.append(data)
        if self._article_depth:
            self.article_text.append(data)


def parse(page_html: str) -> PageParser:
    p = PageParser()
    try:
        p.feed(page_html)
        p.close()
    except Exception as e:  # 壊れた HTML でも取れた分は使う
        print(f"  ! parse warning: {e}", file=sys.stderr)
    return p


def canonical_article(url: str) -> str | None:
    m = ARTICLE_RE.match(url)
    if not m:
        return None
    return f"https://www.yomiuri.co.jp/yomidr/article/{m.group(1)}-{m.group(2)}/"


def article_id(url: str) -> str:
    m = ARTICLE_RE.match(url)
    assert m
    return f"{m.group(1)}-{m.group(2)}"


def abs_url(base: str, href: str) -> str | None:
    if not href or href.startswith(("javascript:", "mailto:", "#", "tel:")):
        return None
    u = urllib.parse.urljoin(base, href.strip())
    parts = urllib.parse.urlsplit(u)
    if parts.scheme not in ("http", "https") or parts.hostname not in ALLOWED_HOSTS:
        return None
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def clean_title(t: str, series_markers: list[str]) -> str:
    """「タイトル : 連載名 : ヨミドクター（読売新聞）」のような表記から記事タイトルだけを残す。"""
    t = " ".join(html.unescape(t or "").split())
    parts = [x.strip() for x in re.split(r"\s+[|｜:：\-－–—]\s+|[|｜]", t) if x.strip()]
    noise = re.compile(r"ヨミドクター|yomiDr|読売新聞|医療・健康・介護", re.I)
    def only_series(x: str) -> bool:
        y = re.sub(r"Dr\.?\s*高野の|[「」『』\"\s　]", "", x)
        return any(y == re.sub(r"[「」『』\s]", "", m) for m in series_markers)
    keep = [x for x in parts if not noise.search(x) and not only_series(x)]
    return (keep[0] if keep else t).strip(" 　")


def jsonld_objects(p: PageParser) -> list[dict]:
    out: list[dict] = []
    for raw in p.jsonld:
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                out.append(d)
                if "@graph" in d:
                    stack.append(d["@graph"])
    return out


def to_date(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip()
    m = re.match(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"(\d{4})(\d{2})(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def auto_tags(text: str) -> list[str]:
    tags = []
    for tag, words in TAG_RULES:
        if any(w in text for w in words):
            tags.append(tag)
    return tags


def extract_article(url: str, p: PageParser, cfg: dict) -> dict:
    markers = cfg["series_markers"]
    ld = jsonld_objects(p)
    ld_article = next((d for d in ld if str(d.get("@type", "")).lower().endswith("article") or d.get("headline")), {})

    raw_title = (
        p.meta.get("og:title")
        or ld_article.get("headline")
        or p.h1
        or p.title
    )
    title = clean_title(raw_title, markers) or clean_title(p.h1 or p.title, markers)

    date = (
        to_date(p.meta.get("article:published_time"))
        or to_date(ld_article.get("datePublished"))
        or to_date(p.meta.get("pubdate") or p.meta.get("date") or p.meta.get("datepublished"))
        or to_date(p.times[0] if p.times else None)
        or to_date(article_id(url).split("-")[0])
    )
    url_date = to_date(article_id(url).split("-")[0])
    if date and url_date:
        gap = (dt.date.fromisoformat(date) - dt.date.fromisoformat(url_date)).days
        if gap < -1 or gap > 7:  # 更新日時が入っている場合は URL の日付を使う
            date = url_date
    desc = html.unescape(p.meta.get("og:description") or p.meta.get("description") or ld_article.get("description") or "")
    desc = " ".join(desc.split())
    image = p.meta.get("og:image") or ""
    return {
        "id": article_id(url),
        "url": url,
        "title": title,
        "date": date,
        "description": desc[:300],
        "image": image,
    }


def series_evidence(p: PageParser, cfg: dict) -> list[str]:
    """ページのどこに連載名・著者名が出てくるかを返す (判定の根拠をレポートに残すため)。"""
    markers = cfg["series_markers"]
    authors = cfg["author_markers"]
    ev = []
    title = " ".join([p.title, p.h1, p.meta.get("og:title", "")])
    meta = " ".join(p.meta.get(k, "") for k in ("description", "og:description", "keywords", "news_keywords", "article:section", "article:tag", "author", "cXenseParse:recs:category", "cxenseparse:recs:category"))
    ld = jsonld_objects(p)
    ld_core = " ".join(
        json.dumps({k: d.get(k) for k in ("headline", "keywords", "articleSection", "isPartOf", "author", "about", "genre") if k in d}, ensure_ascii=False)
        for d in ld
    )
    ld_all = " ".join(json.dumps(d, ensure_ascii=False) for d in ld)
    body = "".join(p.article_text)
    for name, text in (("title", title), ("meta", meta), ("jsonld", ld_core), ("jsonld_other", ld_all), ("body", body)):
        if any(m in text for m in markers):
            ev.append("series@" + name)
        if any(a in text for a in authors):
            ev.append("author@" + name)
    return ev


def is_series_article(p: PageParser, cfg: dict, ev: list[str] | None = None) -> bool:
    """連載の記事かどうか。サイドバーや関連記事欄の誤検出を避けるため、
    タイトル・メタ情報・JSON-LD の主要項目に連載名か著者名があるか、
    本文に連載名と著者名の両方があるときだけ連載の記事とみなす。"""
    ev = series_evidence(p, cfg) if ev is None else ev
    # 著者名だけでは判定しない (高野先生の別の連載・寄稿が混ざるため)
    strong = {"series@title", "series@meta", "series@jsonld"}
    if strong & set(ev):
        return True
    return "series@body" in ev and "author@body" in ev


# ---------------------------------------------------------------------------
# メイン


def load_existing() -> dict:
    if OUT_PATH.exists():
        try:
            return json.loads(OUT_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"articles": []}


def load_id_list(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            m = re.search(r"(\d{8}-[A-Za-z0-9]+)", line)
            if m:
                out.add(m.group(1))
    return out


def load_seeds() -> list[str]:
    if not SEED_PATH.exists():
        return []
    out = []
    for line in SEED_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            c = canonical_article(line)
            if c:
                out.append(c)
    return out


def crawl(cfg: dict, existing: dict, fetcher=fetch, delay: float | None = None, log=print) -> tuple[list[dict], dict]:
    delay = cfg.get("delay_seconds", 1.0) if delay is None else delay
    markers = cfg["series_markers"]
    authors = cfg["author_markers"]
    stats = {"listing_pages": [], "failed": [], "fetched_articles": 0, "decisions": []}
    excluded = load_id_list(EXCLUDE_PATH)
    rejected: set[str] = set()

    known = {a["id"]: a for a in existing.get("articles", [])}
    found: dict[str, dict] = {}
    article_queue: deque[str] = deque()
    queued: set[str] = set()

    def enqueue_article(u: str, front: bool = False):
        c = canonical_article(u)
        if c and c not in queued:
            queued.add(c)
            (article_queue.appendleft if front else article_queue.append)(c)

    def get(u: str):
        time.sleep(delay)
        try:
            final, body = fetcher(u)
            return final, body
        except Exception as e:
            stats["failed"].append(f"{u} ({e.__class__.__name__}: {e})")
            log(f"  x {u}: {e}")
            return None, None

    # ---- 1. 連載一覧ページを探す ----------------------------------------
    listing_queue: deque[tuple[str, bool]] = deque((u, True) for u in cfg["listing_urls"])
    listing_queue.extend((u, False) for u in cfg["discovery_urls"])
    seen_pages: set[str] = set()
    listed_ids: set[str] = set()
    n_pages = 0
    while listing_queue and n_pages < cfg.get("max_listing_pages", 80):
        url, is_series_page = listing_queue.popleft()
        if url in seen_pages:
            continue
        seen_pages.add(url)
        n_pages += 1
        final, body = get(url)
        if not body:
            continue
        seen_pages.add(final)
        p = parse(body)
        page_text = p.title + " " + p.h1 + " " + p.meta.get("og:title", "")
        if not is_series_page and any(m in page_text for m in markers + authors):
            is_series_page = True
        n_links = 0
        for href, text in p.links:
            u = abs_url(final, href)
            if not u:
                continue
            if canonical_article(u):
                if is_series_page:
                    enqueue_article(u)
                    listed_ids.add(article_id(u))
                    n_links += 1
                continue
            hint = text + " " + u
            if any(m in hint for m in markers + authors) or re.search(r"takano", u, re.I):
                listing_queue.append((u, True))
            elif is_series_page:
                same_section = urllib.parse.urlsplit(u).path.startswith(urllib.parse.urlsplit(final).path.rstrip("/").rsplit("/page", 1)[0])
                if same_section and (PAGER_TEXT.match(text or "") or re.search(r"/page/\d+|[?&](?:p|page|pg)=\d+", u)):
                    listing_queue.append((u, True))
        if is_series_page:
            stats["listing_pages"].append(f"{final} (記事リンク {n_links})")
            log(f"  連載一覧: {final} -> 記事リンク {n_links}")

    # ---- 2. 記事ページをたどる ------------------------------------------
    for u in load_seeds():
        enqueue_article(u)
    for a in known.values():
        enqueue_article(a["url"])

    fetch_budget = cfg.get("max_article_fetches", 700)
    # SCRAPE_FULL=1 のときは既知の記事も読み直し、そこからのリンクもたどる (週1回の総点検用)
    full = os.environ.get("SCRAPE_FULL") == "1"
    while article_queue and fetch_budget > 0:
        url = article_queue.popleft()
        aid = article_id(url)
        prev = known.get(aid)
        # 既に取得済みで情報がそろっている記事は再取得しない (サイトへの負荷を抑える)
        if not full and prev and prev.get("title") and prev.get("date"):
            found[aid] = prev
            continue
        fetch_budget -= 1
        final, body = get(url)
        stats["fetched_articles"] += 1
        if not body:
            if prev:
                found[aid] = prev
            continue
        p = parse(body)
        ev = series_evidence(p, cfg)
        member = is_series_article(p, cfg, ev) and aid not in excluded
        info = extract_article(url, p, cfg)
        stats["decisions"].append({"id": aid, "title": info["title"], "listed": aid in listed_ids, "known": prev is not None, "evidence": ev, "accepted": member})
        if not member:
            rejected.add(aid)
            continue
        if prev:
            info = {**prev, **{k: v for k, v in info.items() if v}}
        found[aid] = info
        log(f"  + {info['date']} {info['title']}")
        # 連載一覧ページから記事を拾えなかったときだけ、記事内のリンクをたどって探す
        # (一覧ページが使えるときは、関係のない記事を大量に読みに行かないようにする)
        if not listed_ids:
            for href, _text in p.links:
                u = abs_url(final, href)
                if u and canonical_article(u):
                    enqueue_article(u)

    # 既存の記事で今回たどれなかったものも残す
    # (連載ではないと判定し直した記事と、除外リストの記事は除く)
    for aid, a in known.items():
        if aid not in rejected and aid not in excluded:
            found.setdefault(aid, a)
    return list(found.values()), stats


def finalize(articles: list[dict], existing: dict, cfg: dict) -> dict:
    now = dt.datetime.now(JST)
    prev_first_seen = {a["id"]: a.get("firstSeen") for a in existing.get("articles", [])}
    arts = sorted(articles, key=lambda a: (a.get("date") or "", a["id"]))
    # サイト共通の定型文 (どの記事にも同じ説明が入っている) は概要として使わない
    desc_count: dict[str, int] = {}
    for a in arts:
        if a.get("description"):
            desc_count[a["description"]] = desc_count.get(a["description"], 0) + 1
    for a in arts:
        if a.get("description") and desc_count[a["description"]] >= 3:
            a["description"] = ""
    for i, a in enumerate(arts, 1):
        a["no"] = i
        a["firstSeen"] = prev_first_seen.get(a["id"]) or a.get("firstSeen") or now.strftime("%Y-%m-%d")
        a["tags"] = auto_tags((a.get("title") or "") + " " + (a.get("description") or ""))
    return {
        "series": cfg["series_title"],
        "author": "高野利実",
        "source": "https://www.yomiuri.co.jp/yomidr/",
        "updatedAt": now.isoformat(timespec="minutes"),
        "count": len(arts),
        "articles": arts,
    }


def write_report(data: dict, added: list[dict], stats: dict) -> None:
    """判定の根拠を残す。連載に入らない記事が混ざったときの調整に使う。"""
    L = [f"# 収集レポート ({data['updatedAt']})", "", f"- 合計 {data['count']} 件 / 新規 {len(added)} 件 / 記事ページ取得 {stats['fetched_articles']} 回", ""]
    L.append("## 連載一覧ページ")
    L += [f"- {x}" for x in stats["listing_pages"]] or ["- (見つからず)"]
    for label, ok in (("連載と判定した記事", True), ("連載ではないと判定した記事", False)):
        rows = [d for d in stats["decisions"] if d["accepted"] == ok]
        L += ["", f"## {label} ({len(rows)})", "", "| ID | 一覧に掲載 | 根拠 | タイトル |", "|---|---|---|---|"]
        L += [f"| {d['id']} | {'○' if d['listed'] else ''} | {' '.join(d['evidence'])} | {d['title'][:60]} |" for d in rows]
    if stats["failed"]:
        L += ["", f"## 取得失敗 ({len(stats['failed'])})"] + [f"- {x}" for x in stats["failed"][:100]]
    REPORT_PATH.write_text("\n".join(L) + "\n", encoding="utf-8")


def main() -> int:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    existing = load_existing()
    before = {a["id"] for a in existing.get("articles", [])}
    print(f"既存: {len(before)} 件")
    articles, stats = crawl(cfg, existing)
    data = finalize(articles, existing, cfg)
    added = [a for a in data["articles"] if a["id"] not in before]

    if not data["articles"] and before:
        print("記事を1件も取得できなかったため、既存データを保持します。")
        return 0

    old_cmp = json.dumps(existing.get("articles", []), ensure_ascii=False, sort_keys=True)
    new_cmp = json.dumps(data["articles"], ensure_ascii=False, sort_keys=True)
    if old_cmp != new_cmp or not OUT_PATH.exists():
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"保存: {OUT_PATH} ({data['count']} 件, 新規 {len(added)} 件)")
    else:
        print("変更なし")

    write_report(data, added, stats)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## 連載データ更新\n\n- 合計: **{data['count']} 件**（新規 {len(added)} 件）\n")
            for a in added[:50]:
                f.write(f"  - {a.get('date')} [{a.get('title')}]({a['url']})\n")
            f.write(f"- 見つかった連載一覧ページ: {len(stats['listing_pages'])}\n")
            for s in stats["listing_pages"]:
                f.write(f"  - {s}\n")
            f.write(f"- 記事ページ取得: {stats['fetched_articles']} 回\n")
            if stats["failed"]:
                f.write(f"- 取得失敗: {len(stats['failed'])} 件\n")
                for s in stats["failed"][:30]:
                    f.write(f"  - {s}\n")
    if not data["articles"]:
        print("::warning::記事を1件も見つけられませんでした。scripts/config.json の listing_urls か scripts/seed_urls.txt を見直してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
