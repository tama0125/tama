"""scrape.py の動作確認 (ネットワーク不要)。架空のサイトを fetcher に差し込んでテストする。
実行: python3 -m unittest discover -s tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import scrape  # noqa: E402

CFG = {
    "series_title": "Dr.高野の「腫瘍内科医になんでも聞いてみよう」",
    "series_markers": ["腫瘍内科医になんでも聞いてみよう"],
    "author_markers": ["高野利実"],
    "listing_urls": ["https://www.yomiuri.co.jp/yomidr/column/takano/"],
    "discovery_urls": ["https://www.yomiuri.co.jp/yomidr/"],
    "max_listing_pages": 20,
    "max_article_fetches": 50,
}
A = "https://www.yomiuri.co.jp/yomidr/article/"


def art(aid, title, links=(), series=True):
    sec = "Dr.高野の「腫瘍内科医になんでも聞いてみよう」" if series else "別の連載"
    lk = "".join(f'<a href="/yomidr/article/{l}/">rel</a>' for l in links)
    return f"""<html><head><title>{title} : {sec} : ヨミドクター（読売新聞）</title>
<meta property="og:title" content="{title}">
<meta property="og:description" content="{title}についての説明。抗がん剤の副作用とエビデンス。">
<meta property="article:published_time" content="{aid[:4]}-{aid[4:6]}-{aid[6:8]}T05:00:00+09:00">
</head><body><aside><a href="/yomidr/column/takano/">腫瘍内科医になんでも聞いてみよう</a></aside>
<article><h1>{title}</h1><p>{sec}</p>{lk}</article></body></html>"""


SITE = {
    "https://www.yomiuri.co.jp/yomidr/": '<a href="/yomidr/column/">コラム</a><a href="/yomidr/article/20240101-OYTET50001/">news</a>',
    "https://www.yomiuri.co.jp/yomidr/column/takano/": """<html><head><title>Dr.高野の「腫瘍内科医になんでも聞いてみよう」</title></head><body>
      <a href="/yomidr/article/20240301-OYTET50003/">第3回</a>
      <a href="/yomidr/article/20240201-OYTET50002/">第2回</a>
      <a href="/yomidr/column/takano/page/2/">2</a>
      <a href="/yomidr/column/other/">他の連載</a></body></html>""",
    "https://www.yomiuri.co.jp/yomidr/column/takano/page/2/": """<html><head><title>Dr.高野の「腫瘍内科医になんでも聞いてみよう」 2ページ</title></head><body>
      <a href="https://yomidr.yomiuri.co.jp/article/20230901-OYTET50010/">第1回</a></body></html>""",
    A + "20240301-OYTET50003/": art("20240301", "がんと希望", links=["20240201-OYTET50002", "20240101-OYTET50001"]),
    A + "20240201-OYTET50002/": art("20240201", "標準治療って何？", links=["20231001-OYTET50011"]),
    A + "20230901-OYTET50010/": art("20230901", "腫瘍内科医とは"),
    # 一覧には出ないが、記事のリンクからたどれる古い回
    A + "20231001-OYTET50011/": art("20231001", "主治医との対話"),
    # 別の連載 (サイドバーに連載名リンクがあっても拾わない)
    A + "20240101-OYTET50001/": art("20240101", "別の話題", series=False),
}


def fake_fetch(url):
    if url not in SITE:
        raise OSError("404")
    return url, SITE[url]


class ScrapeTest(unittest.TestCase):
    def run_crawl(self, existing=None):
        arts, stats = scrape.crawl(CFG, existing or {"articles": []}, fetcher=fake_fetch, delay=0, log=lambda *a: None)
        return scrape.finalize(arts, existing or {"articles": []}, CFG), stats

    def test_collects_all_series_articles(self):
        data, stats = self.run_crawl()
        ids = [a["id"] for a in data["articles"]]
        # 一覧ページが使えるときは一覧の記事だけを読む
        self.assertEqual(ids, ["20230901-OYTET50010", "20240201-OYTET50002", "20240301-OYTET50003"])
        self.assertEqual([a["no"] for a in data["articles"]], [1, 2, 3])
        self.assertEqual(len(stats["listing_pages"]), 2)

    def test_follows_links_when_listing_unavailable(self):
        backup = {k: SITE.pop(k) for k in list(SITE) if "/column/" in k}
        try:
            seed = {"articles": [{"id": "20240301-OYTET50003", "url": A + "20240301-OYTET50003/", "title": "", "date": ""}]}
            data, _ = self.run_crawl(seed)
        finally:
            SITE.update(backup)
        ids = [a["id"] for a in data["articles"]]
        self.assertEqual(ids, ["20231001-OYTET50011", "20240201-OYTET50002", "20240301-OYTET50003"])

    def test_metadata(self):
        data, _ = self.run_crawl()
        a = data["articles"][-1]
        self.assertEqual(a["title"], "がんと希望")
        self.assertEqual(a["date"], "2024-03-01")
        self.assertEqual(a["url"], A + "20240301-OYTET50003/")
        self.assertIn("薬物療法", a["tags"])
        self.assertIn("副作用", a["tags"])

    def test_incremental_keeps_old_and_first_seen(self):
        first, _ = self.run_crawl()
        for a in first["articles"]:
            a["firstSeen"] = "2020-01-01"
        old = dict(first)
        SITE_backup = SITE.pop("https://www.yomiuri.co.jp/yomidr/column/takano/page/2/")
        try:
            second, _ = self.run_crawl(old)
        finally:
            SITE["https://www.yomiuri.co.jp/yomidr/column/takano/page/2/"] = SITE_backup
        self.assertEqual(second["count"], 3)
        self.assertTrue(all(a["firstSeen"] == "2020-01-01" for a in second["articles"]))

    def test_full_mode_drops_wrongly_added(self):
        import os
        bad = {"id": "20240101-OYTET50001", "url": A + "20240101-OYTET50001/", "title": "別の話題", "date": "2024-01-01"}
        os.environ["SCRAPE_FULL"] = "1"
        try:
            data, stats = self.run_crawl({"articles": [bad]})
        finally:
            del os.environ["SCRAPE_FULL"]
        self.assertNotIn(bad["id"], [a["id"] for a in data["articles"]])
        self.assertEqual(data["count"], 3)

    def test_clean_title(self):
        m = CFG["series_markers"]
        self.assertEqual(scrape.clean_title("がんと希望 : ヨミドクター（読売新聞）", m), "がんと希望")
        self.assertEqual(scrape.clean_title("がんと希望 : Dr.高野の「腫瘍内科医になんでも聞いてみよう」 : 読売新聞", m), "がんと希望")
        self.assertEqual(scrape.clean_title("がんと希望 | ヨミドクター", m), "がんと希望")
        self.assertEqual(scrape.clean_title("腫瘍内科医になんでも聞いてみよう｜がんと希望", m), "がんと希望")
        self.assertEqual(scrape.clean_title("「がんの不安」…「腫瘍内科医になんでも聞いてみよう」が１冊の本に | ヨミドクター(読売新聞)", m), "「がんの不安」…「腫瘍内科医になんでも聞いてみよう」が１冊の本に")


if __name__ == "__main__":
    unittest.main()
