"""個別HP(自治体・独法・公社などの入札公告ページ)の汎用巡回スクレイパー
sites.yaml に書いた一覧ページを開き、リンク文字列とその周辺テキストから案件を拾う。
サイトごとにHTML構造が違うため、拾えなかった場合は sites.yaml の link_include を調整してください。
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urljoin, urlparse

import yaml
from bs4 import BeautifulSoup

from .common import Http, all_dates, classify_work, is_general_competition, is_priority_relevant, norm

DOC_EXT = (".pdf", ".docx", ".doc", ".xlsx", ".xls", ".zip")


def _robots_ok(http: Http, url: str, cache: dict) -> bool:
    from urllib.robotparser import RobotFileParser

    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in cache:
        rp = RobotFileParser()
        try:
            r = http.get(base + "/robots.txt")
            rp.parse(r.text.splitlines())
        except Exception:
            rp = None  # robots.txt が無ければ許可扱い
        cache[base] = rp
    rp = cache[base]
    return True if rp is None else rp.can_fetch(http.s.headers["User-Agent"], url)


def fetch_rendered(url: str, wait_ms: int = 4000) -> tuple[str, str]:
    """JavaScriptで描画されるサイト用: ヘッドレスブラウザで開いた後のHTMLを返す(最終URL, HTML)"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        br = pw.chromium.launch()
        try:
            pg = br.new_page(locale="ja-JP")
            pg.goto(url, wait_until="networkidle", timeout=60000)
            pg.wait_for_timeout(wait_ms)
            return pg.url, pg.content()
        finally:
            br.close()


def parse_list_page(html: str, base_url: str, site: dict, keywords: list[str], work_types: dict) -> tuple[list[dict], str | None]:
    soup = BeautifulSoup(html, "html.parser")
    include = [norm(x) for x in site.get("link_include", [])]
    kws = [norm(k).split()[0] for k in keywords]
    items, next_url = [], None
    nxt = site.get("pagination")
    for a in soup.find_all("a", href=True):
        label = norm(a.get_text(" ", strip=True))
        href = urljoin(base_url, a["href"])
        if nxt and nxt in label and not next_url:
            next_url = href
        if not label or href.startswith(("mailto:", "javascript:", "#")):
            continue
        # 周辺テキスト(同じ行/li/tr)から日付などを拾う
        ctx_el = a.find_parent(["li", "tr", "dd", "p", "div"]) or a
        ctx = norm(ctx_el.get_text(" ", strip=True))[:600]
        if include and not any(w in label for w in include):
            continue
        if not any(k in label or k in ctx for k in kws):
            continue
        dates = all_dates(ctx)
        item = {
            "id": "site-" + hashlib.sha1(href.encode()).hexdigest()[:16],
            "source": "site",
            "title": label,
            "org": site["name"],
            "prefecture": site.get("prefecture", ""),
            "city": "",
            "level": site.get("level", ""),
            "category": "",
            "procedure": "一般競争入札" if "一般競争" in ctx or "一般競争" in label else "",
            "issue_date": dates[0] if dates else None,
            "deadline": None,
            "opening_date": None,
            "location": "",
            "summary": ctx if ctx != label else "",
            "url": href,
            "attachments": [{"name": label, "url": href}] if href.lower().endswith(DOC_EXT) else [],
            "work_types": classify_work(label + " " + ctx, work_types),
        }
        # 「締切」「開札」「提出期限」付近の日付を割り当て
        for lab, field in (("提出期限|締切|受付期間|申請期間", "deadline"), ("開札", "opening_date")):
            m = re.search(rf"(?:{lab})[^0-9令平RH]{{0,8}}([^\s]{{0,3}}\d{{1,4}}[年./]\d{{1,2}}[月./]\d{{1,2}})", ctx)
            if m and all_dates(m[1]):
                item[field] = all_dates(m[1])[0]
        items.append(item)
    return items, next_url


def collect(cfg: dict, keywords: list[str], work_types: dict, log=print) -> list[dict]:
    sc = cfg["sites"]
    with open(sc["file"], encoding="utf-8") as f:
        sites = (yaml.safe_load(f) or {}).get("sites", [])
    http = Http(cfg["user_agent"], float(sc.get("request_interval_sec", 2)))
    robots: dict = {}
    out: dict[str, dict] = {}
    for site in sites:
        if not site.get("enabled"):
            continue
        for url in site["urls"]:
            page, seen = 0, set()
            while url and url not in seen and page < int(site.get("max_pages", 1)):
                seen.add(url)
                page += 1
                if not _robots_ok(http, url, robots):
                    log(f"[site] robots.txt により除外: {url}")
                    break
                try:
                    if site.get("render") == "js":
                        final, html = fetch_rendered(url)
                    else:
                        r = http.get(url)
                        r.encoding = r.apparent_encoding or r.encoding
                        final, html = r.url, r.text
                    items, url = parse_list_page(html, final, site, keywords, work_types)
                    if page == 1 and not items:
                        n_links = len(BeautifulSoup(html, "html.parser").find_all("a", href=True))
                        log(f"[site] {site['name']}: 該当0件(ページ内リンク{n_links}本)。link_include/renderの設定を確認")
                except Exception as e:
                    log(f"[site] 失敗 {site['name']} {url}: {e}")
                    break
                for it in items:
                    if sc.get("only_general_competition", True) and not is_general_competition(
                        it["procedure"], it["title"], it["summary"]
                    ):
                        continue
                    if not is_priority_relevant(it["title"] + " " + it["summary"], cfg.get("filter", {})):
                        continue
                    out.setdefault(it["id"], it)
                log(f"[site] {site['name']} p{page}: {len(items)}件")
    return list(out.values())
