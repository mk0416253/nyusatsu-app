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


def collect(cfg: dict, http: Http, work_types: dict, log=print) -> list[dict]:
    k = cfg["kkj"]
    t = today()
    d_from = (t - timedelta(days=int(k["past_days"]))).isoformat()
    d_to = (t + timedelta(days=int(k["future_days"]))).isoformat()
    cats = [CATEGORY[c] for c in k.get("categories", ["services"])]
    prefs = k.get("prefectures") or [None]
    found: dict[str, dict] = {}

    for kw in k["keywords"]:
        for cat in cats:
            for pref in prefs:
                start = 1
                while True:
                    params = {
                        "Query": kw,
                        "Category": cat,
                        "CFT_Issue_Date": f"{d_from}/{d_to}",
                        "Count": min(1000, int(k["max_per_keyword"])),
                        "Start": start,
                    }
                    if pref:
                        params["LG_Code"] = pref
                    try:
                        r = http.get(API, params=params)
                        total, items = parse_xml(r.content)
                    except Exception as e:  # 1キーワードの失敗で全体を止めない
                        log(f"[kkj] 失敗 kw={kw} cat={cat}: {e}")
                        break
                    log(f"[kkj] kw={kw} cat={cat} start={start} hit={total} got={len(items)}")
                    for it in items:
                        if pref and it["prefecture"] and it["prefecture"] not in cfg.get("priority_prefectures", []):
                            continue
                        if k.get("only_general_competition", True) and not is_general_competition(
                            it["procedure"], it["title"], it["summary"]
                        ):
                            continue
                        flt = cfg.get("filter", {})
                        if it["prefecture"] in cfg.get("priority_prefectures", []):
                            if not is_priority_relevant(it["title"], flt):
                                continue
                        elif not is_building_consulting(it["title"], it["summary"], flt):
                            continue
                        it["work_types"] = classify_work(it["title"] + " " + it["summary"], work_types)
                        found.setdefault(it["id"], it)
                    start += len(items)
                    if not items or start > min(total, int(k["max_per_keyword"])):
                        break
    return list(found.values())
