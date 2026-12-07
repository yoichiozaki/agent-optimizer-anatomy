# agent-optimizer-anatomy

Microsoft Foundry の Agent Optimizer が、ホスト型エージェントに対して何を、どうやっているのかを、エージェントの側から観測するための実験一式です。記事「Agent Optimizer は結局なにを、どうやって実現しているのか」（yoichiozaki.github.io）の検証用リポジトリです。

## 中身

| パス | 内容 |
|---|---|
| `src/expense-review-agent/` | 観測用のホスト型エージェント（Python、Responses プロトコル、BYO）。題材は経費精算の一次審査で、ツールは同梱 JSON を読むだけのモック |
| `src/expense-review-agent/.agent_configs/baseline/` | 最適化の起点になる指示文・ツール定義・スキル |
| `anatomy/` | 架空の経費規程の参照実装（正解の計算）、シナリオ生成、採点 |
| `datasets/` | train 25 行・validation 12 行・holdout 25 行と、正解（`answers.json`）、カナリア（`canaries.json`） |
| `runs/` | 最適化リクエスト（`azd ai agent optimize --config`） |
| `scripts/` | データ生成、ローカル評価、ジョブ・候補・評価ラン・観測ログの取得、事前見積もり、価格表 |
| `data/raw/` | 取得した生データ。サブスクリプション ID などは取り除いてから置く |
| `notes/discrepancies.md` | ドキュメント間の食い違いの記録 |

## エージェントが記録するもの

`observe.py` がイベントを 1 行の JSON で出します。送り先は標準出力と、プロジェクトに接続したものとは別の Application Insights です（観測用の詳細ログが最適化の入力に混ざらないようにするため）。

- `process_start`: 環境変数の名前一覧、`OPTIMIZATION_*` と `FOUNDRY_AGENT_*` の値、`.agent_configs/` の中身
- `resolver_http`: `load_config()` が候補の設定を取りにいった HTTP 呼び出し
- `config_loaded`: `load_config()` の `source`、指示文・ツール・スキルのハッシュと全文
- `http_request` / `request_start` / `model_call` / `tool_call` / `skill_load` / `request_end`: 依頼ごとのヘッダー、モデル呼び出し、ツール呼び出し、最終回答、トークン数

## 再現手順

課金が発生します。目安は [記事](https://yoichiozaki.github.io/) を参照してください。サブスクリプションが Agent Optimizer の許可リストに入っている必要があります。

モデルは `azure.yaml` で 3 つデプロイします。エージェントは gpt-4.1-mini です（2027-04-14 に提供終了予定）。採点役は gpt-5.4-mini、反省役（最適化）は gpt-5.4 です。作者のサブスクリプションでは gpt-5.4-mini の Global Standard クォータがほかのデプロイで埋まっていたため、採点役だけ DataZoneStandard にしています（単価は 1 割高い）。

ベースラインの `metadata.yaml` には最初 `temperature: 0` を書いていました。しかし `azd ai agent optimize` は投入時にこのファイルを書き直してこの行を消し、最適化サービスが配る設定にも temperature はありません。このため最適化中のエージェントはモデルの既定の temperature で動きます（[notes/discrepancies.md](notes/discrepancies.md) の 22）。ローカルでの比較もこれに揃えています。

```sh
uv sync
uv run pytest                                   # 規程の参照実装・データ・採点・ループのテスト
uv run python -m scripts.generate_data          # データを作り直す（シード固定）
uv run python -m scripts.run_local_eval --split validation --tag fake --fake   # モデルを呼ばずに配管だけ確かめる

azd provision && azd deploy                     # Foundry プロジェクト、モデル 3 つ、エージェント
uv run python -m scripts.estimate runs/run-a.yaml --run run-a --agent expense-review-agent
azd ai agent optimize --config runs/run-a.yaml --debug
uv run python -m scripts.collect_job poll <job-id> --run run-a
uv run python -m scripts.collect_job final <job-id> --run run-a --agent expense-review-agent
uv run python -m scripts.collect_obs --run run-a --since <開始時刻>
```

## ライセンス

MIT
