"""共通: HTTP・日付・分類・入札条件抽出"""
from __future__ import annotations

import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone

import requests

JST = timezone(timedelta(hours=9))


def today() -> date:
    return datetime.now(JST).date()


def norm(s: str | None) -> str:
    """全角英数→半角などに正規化"""
    return unicodedata.normalize("NFKC", s or "").strip()


class Http:
    def __init__(self, user_agent: str, interval: float = 1.0):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = user_agent
        self.interval = interval
        self._last = 0.0

    def get(self, url: str, **kw) -> requests.Response:
        wait = self.interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        kw.setdefault("timeout", 30)
        last_err = None
        for i in range(3):
            try:
                r = self.s.get(url, **kw)
                self._last = time.time()
                r.raise_for_status()
                return r
            except requests.RequestException as e:  # リトライ
                last_err = e
                time.sleep(2 * (i + 1))
        raise last_err  # type: ignore[misc]


# ---------- 日付 ----------
_ERA = {"令和": 2018, "平成": 1988, "昭和": 1925, "R": 2018, "H": 1988}


def parse_date(text: str | None) -> str | None:
    """'2026-12-13', '2026/12/13', '令和8年12月13日', 'R8.12.13' → 'YYYY-MM-DD'"""
    t = norm(text)
    if not t:
        return None
    m = re.search(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", t)
    if m:
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(令和|平成|昭和|R|H)\s*(元|\d{1,2})\s*[年.](\d{1,2})[月.](\d{1,2})", t)
    if m:
        y = 1 if m[2] == "元" else int(m[2])
        return _mk(_ERA[m[1]] + y, int(m[3]), int(m[4]))
    return None


def _mk(y: int, mo: int, d: int) -> str | None:
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def all_dates(text: str) -> list[str]:
    t = norm(text)
    out = []
    for m in re.finditer(
        r"(\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}|(?:令和|平成|R|H)\s*(?:元|\d{1,2})\s*[年.]\d{1,2}[月.]\d{1,2})", t
    ):
        d = parse_date(m[0])
        if d:
            out.append(d)
    return out


# ---------- 分類 ----------
def classify_work(text: str, work_types: dict[str, list[str]]) -> list[str]:
    t = norm(text)
    return [k for k, kws in work_types.items() if any(norm(w) in t for w in kws)]


def status_of(item: dict, ref: date | None = None) -> str:
    """予定 / 受付中 / 終了"""
    ref = ref or today()
    r = ref.isoformat()
    deadline = item.get("deadline")
    issue = item.get("issue_date")
    opening = item.get("opening_date")
    text = norm(item.get("title", ""))
    if deadline:
        if deadline >= r:
            return "受付中" if (not issue or issue <= r) else "予定"
        return "終了"
    if opening and opening < r:
        return "終了"
    if issue and issue > r:
        return "予定"
    if "予定" in text or "事前公表" in text:
        return "予定"
    if issue and issue < (ref - timedelta(days=60)).isoformat():
        return "終了"
    return "受付中"


# ---------- 入札条件の抽出 ----------
_RULES: list[tuple[str, str]] = [
    # (条件ラベル, 正規表現)
    ("一級建築士事務所登録", r"(一級|1級)建築士事務所"),
    ("二級以上の建築士事務所", r"(二級|2級)建築士事務所|建築士事務所(の)?登録"),
    ("管理建築士要件", r"管理建築士"),
    ("技術者: 一級建築士", r"(一級|1級)建築士"),
    ("技術者: 設備設計一級建築士", r"設備設計(一級|1級)建築士"),
    ("技術者: 建築設備士", r"建築設備士"),
    ("技術者: 構造設計一級建築士", r"構造設計(一級|1級)建築士"),
    ("技術者: 耐震診断資格者/評価員", r"耐震診断資格者|耐震判定|評価員|耐震改修支援センター"),
    ("技術者: 技術士", r"技術士"),
    ("技術者: RCCM", r"RCCM"),
    ("技術者: 公共建築工事監理経験等", r"監理技術者|主任技術者"),
    ("実績要件", r"(同種|類似)(業務|施設|建築物)?の?(実績|経験)|業務実績"),
    ("地域要件: 市内/町内業者", r"(市|町|村)内に(本店|本社|主たる営業所|事務所)"),
    ("地域要件: 県内業者", r"(県|都|府|道)内に(本店|本社|主たる営業所|事務所|支店)"),
    ("地域要件: 地域指定あり", r"地域(要件|限定)|本店所在地"),
    ("入札参加資格登録(名簿)", r"(競争入札)?参加資格(者名簿|審査|の登録)|入札参加資格(を有)?"),
    ("電子入札", r"電子入札"),
    ("総合評価落札方式", r"総合評価"),
    ("最低制限価格/低入札", r"最低制限価格|低入札価格"),
    ("共同企業体(JV)可", r"共同企業体|ＪＶ|JV"),
    ("暴力団排除・納税要件", r"暴力団|納税証明|滞納"),
    ("ISO等", r"ISO ?9001|ＩＳＯ"),
]

_GRADE = re.compile(r"([A-D])\s*(?:等級|ランク|級)")
_AMOUNT = re.compile(r"(?:予定価格|概算額|契約予定金額|設計金額|参考額|予算額)[^0-9]{0,12}([0-9][0-9,\.]*)\s*(億|万)?円")
_AMOUNT2 = re.compile(r"([0-9][0-9,\.]*)\s*(億|万)?円\s*(?:\(|（)?(?:税込|税抜|消費税)")
_PERIOD = re.compile(r"(?:履行期限|業務期間|履行期間|工期|納期)[^0-9令平RH]{0,6}((?:令和|平成|R|H)?\s*\d{1,4}\s*[年.]\s*\d{1,2}\s*[月.]\s*\d{1,2}\s*日?)")


def _yen(num: str, unit: str | None) -> int | None:
    try:
        v = float(num.replace(",", ""))
    except ValueError:
        return None
    mul = {"億": 100_000_000, "万": 10_000, None: 1}[unit]
    return int(v * mul)


def extract_conditions(text: str) -> dict:
    """本文から入札条件を抽出。見つからないものは出さない(推測しない)"""
    t = norm(text)
    conds = []
    for label, pat in _RULES:
        if re.search(norm(pat), t):
            conds.append(label)
    # 「二級以上」は一級のみ指定の場合と重複するので整理
    if "一級建築士事務所登録" in conds and "二級以上の建築士事務所" in conds:
        if not re.search(r"(二級|2級)建築士事務所", t):
            conds.remove("二級以上の建築士事務所")
    out: dict = {"conditions": conds}
    g = _GRADE.findall(t)
    if g:
        out["grades"] = sorted(set(g))
    for rx in (_AMOUNT, _AMOUNT2):
        m = rx.search(t)
        if m:
            y = _yen(m[1], m[2])
            if y and y >= 10_000:
                out["amount_yen"] = y
                break
    m = _PERIOD.search(t)
    if m:
        out["period_end"] = parse_date(m[1])
    return out


def is_general_competition(*texts: str) -> bool:
    t = norm(" ".join(texts))
    if "一般競争" in t:
        return True
    # 指名・随意・プロポーザル等のみの明示があれば除外、記載なしは通す
    return not re.search(r"指名競争|随意契約|プロポーザル|企画競争|公募型", t)


def is_relevant(text: str, keywords: list[str]) -> bool:
    t = norm(text)
    return any(norm(k).split()[0] in t for k in keywords)


def is_building_consulting(title: str, summary: str, f: dict) -> bool:
    """建築コンサル業務らしい案件だけ残す(無関係な全文ヒットを除外)"""
    t, full = norm(title), norm(title + " " + summary)
    if any(norm(x) in t for x in f.get("exclude_terms", [])):
        return False
    if not any(norm(x) in t for x in f.get("title_terms", [])):
        return False
    return any(norm(x) in full for x in f.get("building_terms", []))


def is_priority_relevant(title: str, f: dict) -> bool:
    """重点地域用の緩い判定: 除外語がなく、業務語か建築語が題名にある"""
    t = norm(title)
    if any(norm(x) in t for x in f.get("exclude_terms", [])):
        return False
    return any(norm(x) in t for x in f.get("title_terms", []) + f.get("building_terms", []))
