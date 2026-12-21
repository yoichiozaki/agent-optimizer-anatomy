# agent-optimizer-anatomy

Microsoft Foundry の Agent Optimizer が、ホスト型エージェントに対して何を、どうやっているのかを、エージェントの側から観測するための実験一式です。記事「[Agent Optimizer は結局なにを、どうやって実現しているのか](https://yoichiozaki.github.io/ja/blog/agent-optimizer-anatomy)」（[English](https://yoichiozaki.github.io/en/blog/agent-optimizer-anatomy)）の検証用リポジトリで、記事の数字はすべて、ここに置いた生データからスクリプトで出しています。

## 中身

| パス | 内容 |
|---|---|
| `src/expense-review-agent/` | 観測用のホスト型エージェント（Python、Responses プロトコル、BYO）。題材は経費精算の一次審査で、ツールは同梱 JSON を読むだけのモック |
| `src/expense-review-agent/.agent_configs/baseline/` | 最適化の起点になる指示文・ツール定義・スキル。`metadata.yaml` は `azd ai agent optimize` が書き直したもの（下記） |
| `anatomy/` | 架空の経費規程の参照実装（正解の計算）、シナリオ生成、採点 |
| `datasets/` | train 25 行・validation 12 行・holdout 25 行と、正解（`answers.json`）、カナリア（`canaries.json`） |
| `runs/run-a.yaml` | Run A の最適化リクエスト（`azd ai agent optimize --config`） |
| `evals/azure.eval.yaml` | Run B の評価（`azd ai eval init` で作成） |
| `scripts/` | データ生成、ローカル評価、ジョブ・候補・評価ラン・観測ログの取得、事前見積もり、価格表 |
| `analysis/` | 生データから記事の数字を出すスクリプト |
| `data/raw/` | 取得した生データ。接続文字列などの秘密は `scripts/redact.py` で取り除き、Azure の環境を特定できる値は下の表のとおり置き換えてある |
| `data/derived/` | `analysis/` と `scripts/run_local_eval.py` の出力。`run-a/` と `run-b/` が最適化ジョブの解析、`local-eval/` が手元での評価（較正とホールドアウト）、`figures.json` が記事のグラフの数値 |
| `notes/discrepancies.md` | ドキュメント間の食い違いと、観測で確かめた結果 |

`data/` では、公開する前に、Azure の環境と手元の PC を特定できる値を次の文字列に置き換えています。置き換えたのは値だけで、同じ値は同じ文字列になります。解析をやり直すと、コミットしてある `data/derived/` と同じものが出ます。

| 置き換え後 | 元の値 |
|---|---|
| `<account>` | Foundry（AI Services）のアカウント名。エンドポイントのホスト名に入る |
| `<project>` | Foundry のプロジェクト名 |
| `<resource-group>` | リソースグループ名（ポータルの URL に入る） |
| `<subscription>` | ポータルの URL に base64 で入るサブスクリプション ID |
| `<agent-identity>` | エージェントのインスタンスの ID（principal ID と client ID） |
| `<blueprint-principal>`、`<blueprint-client>` | エージェントのブループリントの principal ID と client ID |
| `<agent-guid>` | Foundry でのエージェントの GUID |
| `<local-pc>` | 手元で評価を回した PC のホスト名 |

依頼のヘッダーのうち `x-agent-user-id` は、エージェントが受け取った値の SHA-256 の先頭 12 文字だけを記録しています（`main.py`）。手元で評価を回したときに記録したパス（作業ディレクトリーと設定の置き場所）は、リポジトリーのルートからの相対パスにしています。

## エージェントが記録するもの

`observe.py` がイベントを 1 行の JSON で出します。送り先は標準出力と、プロジェクトに接続したものとは別の Application Insights です（観測用の詳細ログが最適化の入力に混ざらないようにするため）。

- `process_start`: 環境変数の名前一覧、`OPTIMIZATION_*` と `FOUNDRY_AGENT_*` の値、`.agent_configs/` の中身
- `resolver_http`: `load_config()` が候補の設定を取りにいった HTTP 呼び出し
- `config_loaded`: `load_config()` の `source`、指示文・ツール・スキルのハッシュと全文
- `http_request` / `request_start` / `model_call` / `tool_call` / `skill_load` / `request_end`: 依頼ごとのヘッダー、モデル呼び出し、ツール呼び出し、最終回答、トークン数

## 結果の要約

2026 年 12 月 7 日に East US 2 で実行しました。詳しくは記事を見てください。

| | Run A | Run B |
|---|---|---|
| 投げ方 | `--config runs/run-a.yaml`（訓練用 25 行と検証用 12 行、対象は指示文・ツール・スキル、候補の上限 3） | `azd ai eval init` で作った評価を `--eval run-b --no-prompt` で（クイックスタートの手順） |
| 所要時間 | 46 分 | 24 分 |
| エージェントの実行 | 98 回 | 59 回 |
| 最適化の点数（ベースライン → 最良） | 0.679 → 0.714 | 0.513 → 0.534 |
| ホールドアウトの正解率（4 項目一致、25 行 × 3 回） | 40.0% → 48.0%（差の 95% 区間 −5.3〜+22.7 ポイント） | 38.7% → 37.3%（−17.3〜+14.7 ポイント） |
| モデルの費用（小売価格で換算） | 277 円 | 151 円 |

- 各ラウンドで、親と子に同じ訓練用の 3 行を解かせ、子が受理されたときだけ全件で評価していました（GEPA と同じ形）。書き換える部品は 1 ラウンドに 1 つで、指示文、スキル 2 つ、ツールの順に回ります。
- 全件評価からは、候補を生んだ screening の行と同じ番号の行が外れました。外れた候補の点数は評価した行の平均と合わず、同じ行で比べると、Run B の候補はベースラインを上回っていませんでした（`data/derived/<run>/candidates.json` の `full_evaluation`）。
- 試行ごとに、デプロイ済みの版を写した一時版（`draft-<ミリ秒>`）が作られます。`load_config()` は `OPTIMIZATION_CANDIDATE_ID` と `OPTIMIZATION_RESOLVE_ENDPOINT` を使って Resolver API から設定を取り、`OPTIMIZATION_CONFIG` は使われませんでした。
- `task_adherence` の採点役に渡るのは依頼文と最終回答だけで、合否は正解とほとんど関係がありませんでした。受理を左右していたのは、期待する値を書いた行ごとの基準（criteria）の採点です。
- 行ごとの基準の採点は、費用のページの式にも見積もり API にも入っておらず、Run A では総額の 4 割を占めました。

## 再現手順

課金が発生します。目安は記事の第 8 章を参照してください。サブスクリプションが Agent Optimizer の許可リストに入っている必要があります。

モデルは `azure.yaml` で 3 つデプロイします。エージェントは gpt-4.1-mini です（2027-04-14 に提供終了予定）。採点役は gpt-5.4-mini、反省役（最適化）は gpt-5.4 です。作者のサブスクリプションでは gpt-5.4-mini の Global Standard クォータがほかのデプロイで埋まっていたため、採点役だけ DataZoneStandard にしています（単価は 1 割高い）。

ベースラインの `metadata.yaml` には最初 `temperature: 0` を書いていました。しかし `azd ai agent optimize` は投入時にこのファイルを書き直してこの行を消し、最適化サービスが配る設定にも temperature はありません。このため最適化中のエージェントはモデルの既定の temperature で動きます（[notes/discrepancies.md](notes/discrepancies.md) の 22）。ローカルでの比較もこれに揃えています。

### 準備

観測用の Application Insights は、Foundry プロジェクトに接続したものとは別に用意します。その接続文字列と、裏の Log Analytics ワークスペース ID を azd の環境に入れます。同じキーと値を `src/expense-review-agent/obs.local.json`（gitignore 済み）に置くと、環境変数が届かない場合の予備になります。スクリプトは `FOUNDRY_PROJECT_ENDPOINT` と `OBS_LOG_ANALYTICS_WORKSPACE_ID` を環境変数から読むので、`azd env get-values` の値をシェルに読み込んでから実行してください。

```sh
uv sync
uv run pytest                                   # 規程の参照実装・データ・採点・ループ・解析のテスト
uv run python -m scripts.generate_data          # データを作り直す（シード固定）
uv run python -m scripts.run_local_eval --split validation --tag fake --fake   # モデルを呼ばずに配管だけ確かめる

azd provision                                   # Foundry プロジェクトとモデル 3 つ
azd env set OBS_APPLICATIONINSIGHTS_CONNECTION_STRING "<観測用 Application Insights の接続文字列>"
azd env set OBS_LOG_ANALYTICS_WORKSPACE_ID "<その裏の Log Analytics ワークスペース ID>"
azd ai dataset create expense-train --from-file datasets/train.jsonl --version 2 --no-prompt
azd ai dataset create expense-validation --from-file datasets/validation.jsonl --version 2 --no-prompt
set -a; eval "$(azd env get-values)"; set +a
```

`--debug` を付けた azd の出力には接続文字列などが含まれます。`*.log` に書き出してコミットしないでください（gitignore 済み）。

### Run A（最適化リクエストのファイル）

`runs/run-a.yaml` には `target_configuration`（`type: foundry_agent`）が必要です。azd プロジェクトの中では CLI がデプロイ済みのエージェントで置き換えますが、ファイルに書いていないと投入の前に拒否されます。

```sh
azd env set OBS_RUN_TAG run-a && azd deploy
uv run python -m scripts.estimate runs/run-a.yaml --run run-a --agent expense-review-agent   # ジョブを作らない見積もり
azd ai agent optimize --config runs/run-a.yaml --agent expense-review-agent --no-prompt --no-wait -o json > data/raw/run-a/submit.json
uv run python -m scripts.collect_job poll <job-id> --run run-a                                # ジョブが終わるまで記録する
uv run python -m scripts.collect_job versions <job-id> --run run-a --agent expense-review-agent   # 別のシェルで、一時版を記録する
uv run python -m scripts.collect_job final <job-id> --run run-a --agent expense-review-agent
uv run python -m scripts.collect_obs --run run-a --since <投入した時刻>
```

### Run B（クイックスタートの手順）

`azd ai eval init` は既存の値を保ちますが、`azure.yaml` 全体を書き直してコメントを消します。このリポジトリの `azure.yaml` と `evals/azure.eval.yaml` は、その結果に手でコメントを戻したものなので、作り直す必要はありません。

```sh
azd ai eval init --source dataset --dataset expense-train --evaluator builtin.task_adherence \
    --judge-model gpt-5.4-mini --target expense-review-agent --name run-b --no-prompt
azd env set OBS_RUN_TAG run-b && azd deploy
azd ai agent optimize --eval run-b --optimize-model gpt-5.4 --agent expense-review-agent --no-prompt --no-wait -o json > data/raw/run-b/submit.json
# 以降は Run A と同じ（--run run-b）
```

`--no-prompt` だと、CLI はベースラインから最適化の対象を導かず、サービスの自動判定に任せます。`--max-candidates` を省くと候補の上限も送られず、サービスの既定値になります。Run B のジョブは、候補の上限 1、対象は指示文だけになりました。

### 解析（課金なし）

`data/raw/` から `data/derived/` を作り直します。コミットしてある `data/derived/` と同じものが出ます。

```sh
for run in run-a run-b; do
  uv run python -m analysis.requests   --events data/raw/$run/agent_events.jsonl --out data/derived/$run
  uv run python -m analysis.attempts   --events data/raw/$run/agent_events.jsonl --out data/derived/$run
  uv run python -m analysis.timeline   --run data/raw/$run --out data/derived/$run
  uv run python -m analysis.candidates --run data/raw/$run --out data/derived/$run
  uv run python -m analysis.judge      --run data/raw/$run --derived data/derived/$run
  uv run python -m scripts.materialize_configs --events data/raw/$run/agent_events.jsonl --out data/derived/$run/configs
done
uv run python -m analysis.canaries --derived data/derived/run-a --run data/raw/run-a
uv run python -m analysis.costs --run data/raw/run-a --prices data/raw/prices-2026-12-07.json --rows 12 --candidates 3 --out data/derived/run-a
uv run python -m analysis.costs --run data/raw/run-b --prices data/raw/prices-2026-12-07.json --rows 25 --candidates 1 --out data/derived/run-b
uv run python -m analysis.calibration --tags calib3-baseline-train-r2 calib3-baseline-val-r3 --out data/derived/local-eval/calib3-errors.json
```

### ホールドアウトでの比較（課金あり）

エージェントが受け取った設定（`data/derived/<run>/configs/`）を手元で動かし、4 項目すべての一致で採点します。Run A のベースラインはサービスが配ったもの（`attempt-0000`）、Run B のベースラインはデプロイした版がそのまま読んだローカルの `baseline/` です。

```sh
uv run python -m scripts.run_local_eval --split holdout --tag runa-hold-base-r3 --config-dir data/derived/run-a/configs --candidate attempt-0000 --repeat 3
uv run python -m scripts.run_local_eval --split holdout --tag runa-hold-c3-r3   --config-dir data/derived/run-a/configs --candidate attempt-0017 --repeat 3
uv run python -m analysis.holdout --base runa-hold-base-r3 --candidate runa-hold-c3-r3 --prices data/raw/prices-2026-12-07.json --out data/derived/run-a/holdout.json

uv run python -m scripts.run_local_eval --split holdout --tag runb-hold-base-r3 --repeat 3
uv run python -m scripts.run_local_eval --split holdout --tag runb-hold-c1-r3   --config-dir data/derived/run-b/configs --candidate attempt-0003 --repeat 3
uv run python -m analysis.holdout --base runb-hold-base-r3 --candidate runb-hold-c1-r3 --prices data/raw/prices-2026-12-07.json --out data/derived/run-b/holdout.json
```

検証用での確認（`data/derived/run-a/validation-local.json`）は、`--split validation` とタグ `runa-val-base-r3` / `runa-val-c3-r3` で同じことをしたものです。

### 記事のグラフの数値（課金なし）

記事のグラフに使う数値は、上の解析とホールドアウトでの比較の出力からまとめて作ります。出力の `data/derived/figures.json` は、ブログ側に `src/data/agent-optimizer-anatomy-figures.json` としてそのままコピーしています。

```sh
uv run python -m analysis.figures --out data/derived/figures.json
```

記事のスクロールで動く図（ラウンドごとの設定の移り変わり）には、各ラウンドで書き換えた部品の本文と、その本文に入った screening の 3 件の値をまとめた `data/derived/evolution.json` を使います。ブログ側には `src/data/agent-optimizer-anatomy-evolution.json` としてコピーしています。`figures.json` を作ったあとに実行します。

```sh
uv run python -m analysis.evolution --out data/derived/evolution.json
```

2.3 節のファイルビューアーには、ベースラインの 5 つのファイルを最初に書いたときの内容で `data/derived/baseline-files.json` にまとめて使います。azd が最初の投入で `metadata.yaml` を書き直したため（temperature の行が消えた）、作業ツリーではなく最初のコミットから読みます。ブログ側には `src/data/agent-optimizer-anatomy-baseline-files.json` としてコピーしています。

```sh
uv run python -m analysis.baseline_files --out data/derived/baseline-files.json
```

### デプロイしたコードとコミットの対応（課金なし）

エージェントのバージョンに残るのは、azd がアップロードしたコードの zip の SHA-256（`content_hash`）だけで、どのコミットから作ったかは残りません。`scripts.agent_code` は、各バージョンの zip を `azd ai agent code download` で取り出し、中のファイルのパス、サイズ、SHA-256 を `data/raw/agent-code.json` に記録します。zip は作業フォルダーから作られていて、gitignore 済みの `obs.local.json`（観測用の接続先）も入っているので、zip 自体は残しません。

`analysis.versioning` は、この記録をエージェントのフォルダーを変えたコミットと突き合わせ、各実行が評価したコードと、各実行のベースラインがどこから来たかをまとめます。記事の第 10 章の数字は `data/derived/versioning.json` から取っています。

```sh
uv run python -m scripts.agent_code --agent expense-review-agent --versions 1 2 3 4 --out data/raw/agent-code.json
uv run python -m analysis.versioning --out data/derived/versioning.json
```

## ライセンス

MIT
