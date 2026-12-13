"""実行: python -m collector.run [--config config.yaml] [--no-enrich] [--sample]"""
from __future__ import annotations

import argparse
import sys
import time

import yaml

from . import enrich, kkj, sites, store
from .common import Http


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--db", default="data/tenders.sqlite")
    ap.add_argument("--snapshot", default="data/tenders.jsonl.gz")
    ap.add_argument("--out", default="docs/data.json")
    ap.add_argument("--no-enrich", action="store_true")
    ap.add_argument("--sites-only", action="store_true", help="自治体HPの巡回だけ行う")
    ap.add_argument("--skip-sites", action="store_true", help="自治体HPの巡回を省く(10分更新用)")
    ap.add_argument("--only", help="名前にこの文字を含む自治体だけ巡回(動作確認用)")
    ap.add_argument("--past-days", type=int, help="取得する過去日数を上書き(高頻度の差分更新用)")
    ap.add_argument("--enrich-max", type=int, help="本文深掘りの最大件数を上書き")
    a = ap.parse_args(argv)

    cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
    if a.past_days:
        cfg["kkj"]["past_days"] = a.past_days
    if a.enrich_max is not None:
        cfg["enrich"]["max_per_run"] = a.enrich_max
        cfg["enrich"]["time_budget_min"] = min(3, cfg["enrich"].get("time_budget_min", 8))
    if a.only:
        cfg["sites"]["only"] = a.only
        cfg["sites"]["debug"] = True
    con = store.open_db(a.db)
    print("前回データ復元:", store.load_snapshot(con, a.snapshot), "件", flush=True)
    wt = cfg["work_types"]
    kws = cfg["kkj"]["keywords"]

    if cfg["kkj"].get("enabled") and not a.sites_only:
        http = Http(cfg["user_agent"], float(cfg["kkj"].get("request_interval_sec", 1)))
        items = kkj.collect(cfg, http, wt)
        print("kkj:", "新規%d 更新%d" % store.upsert(con, items), flush=True)
        store.export_json(con, a.out); store.save_snapshot(con, a.snapshot)  # 先に保存(深掘りが長引いても結果は残す)

    if cfg["sites"].get("enabled") and not a.skip_sites:
        cfg["_known_ids"] = {r[0] for r in con.execute("SELECT id FROM tenders")}
        items = sites.collect(cfg, kws, wt)
        print("sites:", "新規%d 更新%d" % store.upsert(con, items))

    if cfg["enrich"].get("enabled") and not a.no_enrich:
        http = Http(cfg["user_agent"], 1.5)
        todo = store.pending_enrich(con, int(cfg["enrich"]["max_per_run"]))
        deadline = time.time() + 60 * float(cfg["enrich"].get("time_budget_min", 8))
        done = []
        for it in todo:
            if time.time() > deadline:
                print("enrich: 時間切れのため残りは次回に回します", flush=True)
                break
            enrich.enrich_item(it, http, int(cfg["enrich"]["max_pdf_pages"]))
            it["enriched"] = True  # 失敗しても再試行ループを避ける
            done.append(it)
            if len(done) % 10 == 0:
                print(f"enrich: {len(done)}件", flush=True)
        store.upsert(con, done)
        print(f"enrich: {len(done)}件 完了", flush=True)

    store.save_snapshot(con, a.snapshot)
    n = store.export_json(con, a.out)
    print(f"出力: {a.out} ({n}件)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
