"""公告ページ/PDFの本文を取得して入札条件を抽出(取得できた分だけ・推測しない)"""
from __future__ import annotations

import io

from bs4 import BeautifulSoup

from .common import Http, extract_conditions, norm


def fetch_text(http: Http, url: str, max_pdf_pages: int = 6) -> str:
    r = http.get(url, stream=True)
    try:
        if int(r.headers.get("Content-Length", 0)) > 6_000_000:  # 大きすぎるファイルは読まない
            r.close()
            return ""
    except ValueError:
        pass
    ctype = r.headers.get("Content-Type", "").lower()
    if "pdf" in ctype or url.lower().endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError:
            return ""
        rd = PdfReader(io.BytesIO(r.content))
        return "\n".join((p.extract_text() or "") for p in rd.pages[:max_pdf_pages])
    if url.lower().endswith(".docx") or "wordprocessingml" in ctype:
        try:
            import docx  # python-docx
        except ImportError:
            return ""
        d = docx.Document(io.BytesIO(r.content))
        return "\n".join(p.text for p in d.paragraphs)
    if "html" in ctype or "text" in ctype or not ctype:
        r.encoding = r.apparent_encoding or r.encoding
        soup = BeautifulSoup(r.text, "html.parser")
        for t in soup(["script", "style", "nav", "header", "footer"]):
            t.decompose()
        return soup.get_text("\n", strip=True)
    return ""


def enrich_item(item: dict, http: Http, max_pdf_pages: int, log=print) -> None:
    """item に conditions/grades/amount_yen/period_end を追記。本文取得に失敗しても概要から抽出"""
    texts = [item.get("title", ""), item.get("summary", "")]
    urls = [item.get("url", "")] + [a["url"] for a in item.get("attachments", [])][:2]
    for u in [x for x in urls if x]:
        try:
            texts.append(fetch_text(http, u, max_pdf_pages)[:60000])
            item["enriched"] = True
        except Exception as e:
            log(f"[enrich] 取得失敗 {u}: {e}")
    info = extract_conditions(norm("\n".join(texts)))
    item.update(info)
