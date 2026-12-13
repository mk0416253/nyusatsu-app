import json, sys, tempfile, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from collector import kkj, sites, store
from collector.common import extract_conditions, parse_date, status_of, classify_work
import yaml, datetime

XML = """<?xml version="1.0" encoding="UTF-8"?>
<Results><SearchHits>2</SearchHits><SearchResults>
<SearchResult><ResultId>1</ResultId><Key>k1</Key><ProjectName>令和9年度 市民会館 耐震診断業務委託</ProjectName>
<PrefectureName>東京都</PrefectureName><CityName>○○市</CityName><OrganizationName>○○市</OrganizationName>
<CftIssueDate>2026-12-20</CftIssueDate><TenderSubmissionDeadline>2027-01-15</TenderSubmissionDeadline>
<Category>役務</Category><ProcedureType>一般競争入札</ProcedureType>
<ProjectDescription>一級建築士事務所の登録を有し、市内に本店を有する者。耐震診断資格者を配置。予定価格 1,200万円。電子入札。</ProjectDescription>
<ExternalDocumentURI>https://example.lg.jp/a.pdf</ExternalDocumentURI></SearchResult>
<SearchResult><ResultId>2</ResultId><Key>k2</Key><ProjectName>庁舎 実施設計業務(指名競争)</ProjectName>
<PrefectureName>神奈川県</PrefectureName><CftIssueDate>2025-04-01</CftIssueDate><TenderSubmissionDeadline>2025-04-20</TenderSubmissionDeadline>
<ProcedureType>指名競争入札</ProcedureType></SearchResult>
</SearchResults></Results>""".encode()

def test_xml():
    total, items = kkj.parse_xml(XML)
    assert total == 2 and len(items) == 2
    assert items[0]["deadline"] == "2027-01-15" and items[0]["level"] == "市区町村"

def test_conditions():
    c = extract_conditions("一級建築士事務所の登録、市内に本店を有する者、耐震診断資格者、予定価格 1,200万円、電子入札、A等級")
    assert "一級建築士事務所登録" in c["conditions"] and "地域要件: 市内/町内業者" in c["conditions"]
    assert c["amount_yen"] == 12_000_000 and c["grades"] == ["A"]

def test_dates():
    assert parse_date("令和8年12月13日") == "2026-12-13" and parse_date("R8.4.1") == "2026-04-01"

def test_status():
    d = datetime.date(2026, 12, 13)
    assert status_of({"deadline": "2027-01-15", "issue_date": "2026-12-20"}, d) == "予定"
    assert status_of({"deadline": "2026-12-20", "issue_date": "2026-12-01"}, d) == "受付中"
    assert status_of({"deadline": "2025-04-20"}, d) == "終了"

def test_site_and_store():
    html = '<ul><li>令和8年12月1日 <a href="/k1.pdf">○○小学校 工事監理業務 一般競争入札公告</a></li><li><a href="/x">道路清掃</a></li></ul>'
    cfg = yaml.safe_load(open("config.yaml"))
    items, nxt = sites.parse_list_page(html, "https://x.jp/", {"name": "X市", "link_include": []}, cfg["kkj"]["keywords"], cfg["work_types"])
    assert len(items) == 1 and items[0]["issue_date"] == "2026-12-01" and "工事監理" in items[0]["work_types"]
    _, kitems = kkj.parse_xml(XML)
    with tempfile.TemporaryDirectory() as d:
        con = store.open_db(d + "/t.sqlite")
        assert store.upsert(con, items + kitems) == (3, 0)
        assert store.upsert(con, items) == (0, 1)
        n = store.export_json(con, d + "/o.json")
        data = json.load(open(d + "/o.json"))
        assert n == 3 and {i["status"] for i in data["items"]} <= {"予定", "受付中", "終了"}


def test_filter_and_snapshot():
    from collector.common import is_building_consulting
    f = yaml.safe_load(open("config.yaml"))["filter"]
    assert is_building_consulting("○○小学校 耐震診断業務委託", "", f)
    assert not is_building_consulting("道路設計業務委託", "市営住宅", f)
    assert not is_building_consulting("庁舎清掃業務", "建物", f)
    assert not is_building_consulting("文書管理システム設計", "庁舎", f)
    _, items = kkj.parse_xml(XML)
    with tempfile.TemporaryDirectory() as d:
        con = store.open_db(d + "/a.sqlite"); store.upsert(con, items); store.save_snapshot(con, d + "/s.gz")
        con2 = store.open_db(d + "/b.sqlite"); assert store.load_snapshot(con2, d + "/s.gz") == 2


def test_priority():
    from collector.common import is_priority_relevant
    f = yaml.safe_load(open("config.yaml"))["filter"]
    assert is_priority_relevant("市営住宅 外壁改修工事に係る調査", f)
    assert not is_priority_relevant("庁舎清掃業務", f)
