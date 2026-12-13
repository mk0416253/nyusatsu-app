# 建築コンサル 入札情報アプリ

一般競争入札(過去・受付中・公告予定)を自動収集し、入札条件つきでスマホから検索できます。

## 仕組み
1. `collector/kkj.py` … 官公需情報ポータルAPI(国・独法・都道府県・市区町村を横断)
2. `collector/sites.py` … `sites.yaml` に書いた個別HP(UR・NEXCO・各市HPなど)を巡回(robots.txt遵守)
3. `collector/enrich.py` … 公告ページ/PDF/Word本文から入札条件を抽出(資格・等級・地域要件・金額目安など)
4. SQLite(`data/tenders.sqlite`)に蓄積 → `docs/data.json` を出力
5. `docs/index.html` … 検索・絞込画面(受付中/予定/過去、都道府県、業務種別、条件)

## 使い方
```
pip install -r requirements.txt
python -m collector.run          # 収集して docs/data.json を更新
python -m http.server -d docs    # http://localhost:8000 で確認
python -m pytest tests           # テスト
```
- 対象キーワード・期間・都道府県は `config.yaml`
- 個別HPは `sites.yaml` の `enabled: true` と `urls` を実際のページに変更
- GitHubに置けば `.github/workflows/collect.yml` が10分ごと(差分)・毎朝6時(全件)に自動収集。結果は `data` ブランチに上書き保存され、Pages(Branch: data / root)で公開します

## 注意
- 条件は文章からの自動抽出です。見つからない項目は空欄(推測しません)。必ず公告原本を確認してください。
- 「予定」は公告前の事前公表等。官公需ポータルに載らない案件は個別HP設定で補完してください。
- 出典表示(官公需情報ポータルサイト)は画面フッターに入れています。
- 過去データはAPIの保持範囲内(`past_days`)。毎日実行するほど蓄積されます。
