"""個別HP(自治体・独法・公社などの入札公告ページ)の汎用巡回スクレイパー
sites.yaml に書いた一覧ページを開き、リンク文字列とその周辺テキストから案件を拾う。
サイトごとにHTML構造が違うため、拾えなかった場合は sites.yaml の link_include を調整してください。
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urljoin, urlparse

import yaml
from bs4 import BeautifulSoup

from .common import Http, all_dates, parse_date, today, classify_work, is_general_competition, is_priority_relevant, norm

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


def _get_html(http: Http, site: dict, url: str) -> tuple[str, str]:
    if site.get("render") == "js":
        return fetch_rendered(url)
    r = http.get(url)
    r.encoding = r.apparent_encoding or r.encoding
    return r.url, r.text


def expand_follow(http: Http, site: dict, url: str, log) -> list[str]:
    """入口ページから「令和8年度入札一覧」のような下位ページのリンクを辿る(新しい順に limit 件)"""
    fo = site.get("follow")
    if not fo:
        return [url]
    final, html = _get_html(http, site, url)
    soup = BeautifulSoup(html, "html.parser")
    urls = []
    for a in soup.find_all("a", href=True):
        if norm(fo["match"]) in norm(a.get_text(" ", strip=True)):
            u = urljoin(final, a["href"])
            if u not in urls:
                urls.append(u)
    urls = urls[: int(fo.get("limit", 1))]
    log(f"[site] {site['name']}: 下位ページ {len(urls)}件を巡回")
    return urls


CRAWL_DEFAULT = r"入札|公告|公表|発注|契約|業務委託|委託|設計|監理|建築|建設|工事|コンサル"
CRAWL_SKIP = r"参加資格|資格申請|様式|ダウンロード|要綱|規則|契約書|入札結果|落札結果|結果|低入札|電子入札システム|ログイン"


def crawl_pages(http: Http, site: dict, url: str, log) -> list[str]:
    """入口ページ(カテゴリ/目次)から、入札公告が載っていそうな同一サイト内の下位ページを拾う"""
    final, html = _get_html(http, site, url)
    host = urlparse(final).netloc
    soup = BeautifulSoup(html, "html.parser")
    pat = re.compile(site.get("crawl_match", CRAWL_DEFAULT))
    skip = re.compile(site.get("crawl_skip", CRAWL_SKIP))
    urls = [final]
    for a in soup.find_all("a", href=True):
        label = norm(a.get_text(" ", strip=True))
        u = urljoin(final, a["href"]).split("#")[0]
        if urlparse(u).netloc != host or u in urls or u.lower().endswith(DOC_EXT):
            continue
        if pat.search(label) and not skip.search(label):
            urls.append(u)
    urls = urls[: 1 + int(site.get("crawl_limit", 10))]
    log(f"[site] {site['name']}: 下位ページ候補 {len(urls) - 1}件")
    return urls


def collect_bundle(http: Http, site: dict, url: str, cfg: dict, work_types: dict, log) -> list[dict]:
    """「○月○日入札情報」のように1文書に複数案件がまとまるサイト用:
    文書本文を読み、設計・監理・診断などに当たる行があれば1件として登録(行は概要に残す)"""
    from .enrich import fetch_text

    flt = cfg.get("filter", {})
    terms = [norm(x) for x in flt.get("title_terms", [])]
    bterms = [norm(x) for x in flt.get("building_terms", [])]
    excl = [norm(x) for x in flt.get("exclude_terms", [])]
    final, html = _get_html(http, site, url)
    soup = BeautifulSoup(html, "html.parser")
    bm = site.get("bundle_match", "入札")
    matches = [norm(x) for x in (bm if isinstance(bm, list) else [bm])]
    cutoff = (today() - timedelta(days=int(site.get("bundle_days", 45)))).isoformat()
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        label = norm(a.get_text(" ", strip=True))
        href = urljoin(final, a["href"])
        if not any(m in label for m in matches) or href in seen:
            continue
        seen.add(href)
        d = (all_dates(label) or [None])[0]
        if not d:  # 「11月27日(一般)」のように年が無いリンクは、URLの20261127 などから日付を補う
            m = re.search(r"(20\d{2})(\d{2})(\d{2})", href)
            d = parse_date(f"{m[1]}-{m[2]}-{m[3]}") if m else None
        if d and d < cutoff:
            continue
        doc_id = "site-" + hashlib.sha1(href.encode()).hexdigest()[:16]
        if d and d < today().isoformat() and doc_id in cfg.get("_known_ids", ()):
            continue  # 開札済みで取得済みの文書は再取得しない(10分ごとの更新を軽くする)
        try:
            text = norm(fetch_text(http, href, int(cfg["enrich"].get("max_pdf_pages", 6))))
        except Exception as e:
            log(f"[site] 文書取得失敗 {href}: {e}")
            continue
        if len(seen) <= 3:
            log(f"[debug] 文書 {label} 本文{len(text)}文字 先頭: {text[:150].replace(chr(10), ' ')}")
        hits = []
        for line in re.split(r"[\n\r]+", text):
            if any(t in line for t in terms + bterms) and not any(x in line for x in excl):
                hits.append(line.strip()[:120])
        if not hits:
            continue
        proc = "指名競争入札" if "指名" in label else ("一般競争入札" if ("一般" in label or "一般競争" in text[:3000]) else "")
        out.append({
            "id": "site-" + hashlib.sha1(href.encode()).hexdigest()[:16], "source": "site",
            "title": f"{label} {hits[0][:60]}" + (f" ほか{len(hits) - 1}件" if len(hits) > 1 else ""), "org": site["name"],
            "prefecture": site.get("prefecture", ""), "city": "", "level": site.get("level", ""),
            "category": "", "procedure": proc, "issue_date": d, "deadline": d, "opening_date": d,
            "location": "", "summary": " / ".join(hits)[:1400], "url": href, "attachments": [],
            "work_types": classify_work(" ".join(hits), work_types),
        })
    log(f"[site] {site['name']}: 文書{len(seen)}件を確認、該当{len(out)}件")
    return out


def _collect_site(site: dict, cfg: dict, keywords: list[str], work_types: dict, log) -> list[dict]:
    sc = cfg["sites"]
    http = Http(cfg["user_agent"], float(sc.get("request_interval_sec", 1.0)))
    robots: dict = {}
    out: dict[str, dict] = {}
    urls: list[str] = []
    for u in site["urls"]:
        try:
            for f in expand_follow(http, site, u, log):
                urls += crawl_pages(http, site, f, log) if site.get("crawl") else [f]
        except Exception as e:
            log(f"[site] 失敗 {site['name']} {u}: {e}")
    for url in urls:
        if site.get("bundle"):
            try:
                for it in collect_bundle(http, site, url, cfg, work_types, log):
                    out.setdefault(it["id"], it)
            except Exception as e:
                log(f"[site] 失敗 {site['name']} {url}: {e}")
            continue
        page, seen = 0, set()
        while url and url not in seen and page < int(site.get("max_pages", 1)):
            seen.add(url)
            page += 1
            if not _robots_ok(http, url, robots):
                log(f"[site] robots.txt により除外: {url}")
                break
            try:
                final, html = _get_html(http, site, url)
                items, url = parse_list_page(html, final, site, keywords, work_types)
            except Exception as e:
                log(f"[site] 失敗 {site['name']} {url}: {e}")
                break
            if not items and (site.get("render") == "js" or site.get("debug") or sc.get("debug")):
                links = BeautifulSoup(html, "html.parser").find_all("a", href=True)
                log(f"[debug] {site['name']} {final}: 本文{len(html)}文字 リンク{len(links)}本")
                for a in links[:int(site.get("debug_links", 200))]:
                    log(f"[debug]   {norm(a.get_text(' ', strip=True))[:50]} | {urljoin(final, a['href'])[:110]}")
            for it in items:
                if sc.get("only_general_competition", True) and not is_general_competition(it["procedure"], it["title"], it["summary"]):
                    continue
                if not is_priority_relevant(it["title"] + " " + it["summary"], cfg.get("filter", {})):
                    continue
                out.setdefault(it["id"], it)
    log(f"[site] {site['name']}: {len(out)}件")
    return list(out.values())


def collect(cfg: dict, keywords: list[str], work_types: dict, log=print) -> list[dict]:
    sc = cfg["sites"]
    with open(sc["file"], encoding="utf-8") as f:
        sites = [x for x in (yaml.safe_load(f) or {}).get("sites", []) if x.get("enabled")]
    if sc.get("only"):
        sites = [x for x in sites if sc["only"] in x["name"]]
    js = [x for x in sites if x.get("render") == "js"]
    plain = [x for x in sites if x.get("render") != "js"]
    out: dict[str, dict] = {}

    def run(site):
        try:
            return _collect_site(site, cfg, keywords, work_types, log)
        except Exception as e:  # 1サイトの失敗で全体を止めない
            log(f"[site] 失敗 {site['name']}: {e}")
            return []

    with ThreadPoolExecutor(max_workers=int(sc.get("workers", 8))) as ex:
        for res in ex.map(run, plain):
            for it in res:
                out.setdefault(it["id"], it)
    for site in js:  # ブラウザ描画は1つずつ
        for it in run(site):
            out.setdefault(it["id"], it)
    log(f"[site] 合計 {len(out)}件(対象{len(sites)}サイト)")
    return list(out.values())
