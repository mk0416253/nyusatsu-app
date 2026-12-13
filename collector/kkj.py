"""官公需情報ポータルサイト(中小企業庁)検索API からの収集
API: https://www.kkj.go.jp/api/  (応答はXML)
 - 国・独立行政法人・都道府県・市区町村の公告を横断検索できる公式API
 - 利用時は出典として「官公需情報ポータルサイト」を表示(画面フッターに記載済み)
"""
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from datetime import timedelta

from .common import Http, classify_work, is_building_consulting, is_general_competition, is_priority_relevant, norm, parse_date, today

API = "https://www.kkj.go.jp/api/"
CATEGORY = {"construction": "1", "goods": "2", "services": "3"}
PREF_NAME = {
    "24": "三重県", "25": "滋賀県", "26": "京都府", "27": "大阪府", "28": "兵庫県", "29": "奈良県", "30": "和歌山県",
    "31": "鳥取県", "32": "島根県", "33": "岡山県", "34": "広島県", "35": "山口県",
    "40": "福岡県", "41": "佐賀県", "42": "長崎県", "43": "熊本県", "44": "大分県", "45": "宮崎県", "46": "鹿児島県", "47": "沖縄県",
}


def _text(el: ET.Element, tag: str) -> str:
    c = el.find(tag)
    return (c.text or "").strip() if c is not None and c.text else ""


def parse_xml(xml_bytes: bytes) -> tuple[int, list[dict]]:
    """XML → (総ヒット数, 正規化レコード一覧)"""
    root = ET.fromstring(xml_bytes)
    hits_el = root.find(".//SearchHits")
    total = int(hits_el.text) if hits_el is not None and hits_el.text else 0
    items = []
    for r in root.iter("SearchResult"):
        title = _text(r, "ProjectName")
        key = _text(r, "Key") or _text(r, "ResultId") or title
        desc = _text(r, "ProjectDescription")[:1500]
        atts = []
        for a in r.iter("Attachment"):
            atts.append({"name": _text(a, "Name"), "url": _text(a, "Uri")})
        pref = _text(r, "PrefectureName")
        city = _text(r, "CityName")
        org = _text(r, "OrganizationName")
        level = "国・独法等" if not pref or pref in ("全国", "") else ("都道府県" if not city else "市区町村")
        items.append(
            {
                "id": "kkj-" + hashlib.sha1(key.encode()).hexdigest()[:16],
                "source": "kkj",
                "title": title,
                "org": org,
                "prefecture": pref,
                "city": city,
                "level": level,
                "category": _text(r, "Category"),
                "procedure": _text(r, "ProcedureType"),
                "issue_date": parse_date(_text(r, "CftIssueDate")),
                "deadline": parse_date(_text(r, "TenderSubmissionDeadline")),
                "opening_date": parse_date(_text(r, "OpeningTendersEvent")),
                "location": _text(r, "Location"),
                "summary": desc,
                "url": _text(r, "ExternalDocumentURI"),
                "attachments": atts,
            }
        )
    return total, items


def _keep(it: dict, cfg: dict, work_types: dict, relaxed: bool) -> bool:
    k = cfg["kkj"]
    if k.get("only_general_competition", True) and not is_general_competition(it["procedure"], it["title"], it["summary"]):
        return False
    flt = cfg.get("filter", {})
    if relaxed:
        if not is_priority_relevant(it["title"], flt):
            return False
    elif not is_building_consulting(it["title"], it["summary"], flt):
        return False
    it["work_types"] = classify_work(it["title"] + " " + it["summary"], work_types)
    return True


def _page_through(http: Http, base: dict, limit: int, log, tag: str):
    """1条件を最後まで取得するジェネレータ。1ページ目の失敗は例外で返す"""
    start = 1
    while True:
        r = http.get(API, params={**base, "Count": min(1000, limit), "Start": start})
        total, items = parse_xml(r.content)
        log(f"[kkj] {tag} start={start} hit={total} got={len(items)}")
        yield from items
        start += len(items)
        if not items or start > min(total, limit):
            return


def collect(cfg: dict, http: Http, work_types: dict, log=print) -> list[dict]:
    k = cfg["kkj"]
    t = today()
    rng = f'{(t - timedelta(days=int(k["past_days"]))).isoformat()}/{(t + timedelta(days=int(k["future_days"]))).isoformat()}'
    cats = [CATEGORY[c] for c in k.get("categories", ["services"])]
    prefs = k.get("prefectures") or [None]
    sweep = bool(k.get("region_sweep")) and prefs != [None]
    limit = int(k["max_per_keyword"])
    found: dict[str, dict] = {}

    def add(items, relaxed):
        for it in items:
            if _keep(it, cfg, work_types, relaxed):
                found.setdefault(it["id"], it)

    for pref in prefs:
        name = PREF_NAME.get(pref or "", "")
        relaxed = bool(pref)
        done = False
        if sweep:
            # 地域一括: キーワードなしで、その都道府県の全公告を取り、手元で絞る(取りこぼし防止)
            try:
                for cat in cats:
                    for it in _page_through(http, {"LG_Code": pref, "Category": cat, "CFT_Issue_Date": rng}, limit * 20, log, f"{name} cat={cat}"):
                        if it["prefecture"] and name and it["prefecture"] != name:
                            continue
                        add([it], relaxed)
                done = True
            except Exception as e:
                log(f"[kkj] {name} 一括取得に失敗、キーワード検索に切替: {e}")
        if done:
            continue
        for kw in k["keywords"]:
            for cat in cats:
                try:
                    base = {"Query": kw, "Category": cat, "CFT_Issue_Date": rng}
                    if pref:
                        base["LG_Code"] = pref
                    for it in _page_through(http, base, limit, log, f"{name} kw={kw} cat={cat}"):
                        if pref and it["prefecture"] and name and it["prefecture"] != name:
                            continue
                        add([it], relaxed)
                except Exception as e:
                    log(f"[kkj] 失敗 {name} kw={kw} cat={cat}: {e}")
    return list(found.values())
