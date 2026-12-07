# ドキュメント間の食い違いの記録

確認日: 2026-12-07。正とするのは最新の Learn と、手元で実行した CLI の `--help`（azd 1.40.1、`microsoft.foundry` 1.3.0 = `azure.ai.agents` 1.3.0、`azure.ai.evaluations` 1.0.0-beta.2）と、パッケージのコード。

出典の略記

| 略記 | 出典 |
|---|---|
| 概要 | [Agent optimizer overview](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/agent-optimizer-overview)（更新 2026-11-30） |
| 費用 | [Agent optimizer costs](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/agent-optimizer-costs)（更新 2026-11-30） |
| QS | [Quickstart: Optimize a hosted agent](https://learn.microsoft.com/en-us/azure/foundry/agents/quickstarts/quickstart-optimize-hosted-agent)（更新 2026-12-06） |
| ready | [Make your agent optimizer-ready](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/make-agent-optimizer-ready)（更新 2026-12-05） |
| データ | [Create an optimizer dataset](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/create-optimizer-dataset)（更新 2026-11-24） |
| 実行 | [Optimize agent targets](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/optimize-agent-targets)（更新 2026-11-24） |
| B0602 | [The agent optimization loop and how we built it in Foundry](https://commandline.microsoft.com/the-agent-optimization-loop-and-how-we-built-it-in-foundry/) |
| B0807 | [From Good to Great](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/from-good-to-great-we-put-agent-optimizer-to-the-test-in-microsoft-foundry/4543982) |
| B0901 | [Six Lessons for Reliable Agent Optimizer Gains](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/six-lessons-for-reliable-agent-optimizer-gains-on-harder-agents/4551357/) |
| B1202 | [From Evaluation to a Better Agent](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/agent-optimizer-in-microsoft-foundry-from-evaluation-to-a-better-agent/4576836) |
| pkg | [azure-ai-agentserver-optimization](https://pypi.org/project/azure-ai-agentserver-optimization/) 1.0.0b1（PyPI 唯一の版、2026-06-01）のソース。GitHub main には未リリースの 1.0.0b2 がある |
| SDK | azure-ai-projects 2.11.0 の API モデル定義と docstring |
| CLI | [Azure/azure-dev](https://github.com/Azure/azure-dev) の `cli/azd/extensions/azure.ai.agents`（ソース）と `--help` |
| サンプル | [optimization-customer-support](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/bring-your-own/responses/optimization-customer-support)（commit 328527e 時点） |

## 一覧

| # | 項目 | 記述 A | 記述 B | 手元で確かめた正 |
|---|---|---|---|---|
| 1 | `azd ai agent eval` | B0602 は `eval init` / `eval run`、B0807 は `eval generate`、実行 は「`azd ai agent eval generate` が eval.yaml を書く」 | QS・データ: 非推奨。移行案内を出すだけ | help: `Command "eval" is deprecated ... only provides migration guidance` |
| 2 | `eval.yaml` | 実行: 設定の中心。ルートの eval.yaml を自動検出、`--config eval.yaml`。概要: ターゲットは baseline と「eval.yaml の設定」で有効化、モデル選択は eval.yaml の `model_search_space` | QS・データ: legacy の eval.yaml は非対応。トップに `agent` キーを持つ `--config` はエラー | help: `--config` は「最適化リクエストのファイル」。`Legacy agent eval.yaml files are not supported.` モデル探索は `--target-model` と `--goal reduce_cost`。サンプルはまだ eval.yaml を同梱し README も使う前提 |
| 3 | 候補の設定の届け方 | ready: 最適化中は `OPTIMIZATION_CONFIG` に候補の JSON が入る | pkg: inline は「評価中の一時バージョン用、廃止予定」。サンプル README: 評価中は `OPTIMIZATION_CANDIDATE_ID` | Run A の実測: 一時バージョンの環境変数は `OPTIMIZATION_CANDIDATE_ID` と `OPTIMIZATION_RESOLVE_ENDPOINT`。`OPTIMIZATION_CONFIG` はなく、`load_config()` が `{endpoint}/candidates/{id}/config` を GET した。ベースラインも同じ経路 |
| 4 | `max_candidates` の既定値 | 実行: 5 | SDK: 省略時 1（「full evaluation する非ベースライン候補の上限」） | help: 「service default when omitted」。Run B の実測: 省略したら作られたジョブは `max_candidates: 1` |
| 5 | 候補 2 つの所要時間 | QS: 15〜20 分 | 実行: 5〜10 分（3〜10 タスク） | Run A の実測: 候補 3 つ（screening 9 回、検証 12 行）で 46 分 |
| 6 | ツール最適化の範囲 | 概要: 型・既定値・required は変えない。SDK: 名前とパラメーターの JSON Schema は保つ。B0901: スキーマは変えない | 実行: enum や required を足す | Run A の実測: ツールを書き換えた 3 候補とも、関数とパラメーターの説明だけが変わり、型・required・enum は変わらなかった |
| 7 | スキル | 概要: 既存スキルの本文を改善。B1202: existing skills | ready: 新しいスキルを発見・作成。SDK: 生成または変更。サンプル README: スキル発見 | Run A の実測: スキルを書き換えた 4 候補とも本文だけが変わった。説明は変わらず、新しいスキルも足されなかった |
| 8 | metadata.yaml | ready: `model` と `instruction_file` は必須、ツールのキーは `tools_file` | pkg: 全項目任意、キーは `tool_file`（未知のキーは無視）。CLI: `tool_file` を優先し、古い `tools_file` も読む | サンプルの metadata.yaml には `model` がない |
| 9 | 既定値の差 | pkg: キーがなければ `tools.json` と `skills` を既定で読む | CLI: スキルは `skills` / `skill` ディレクトリーを自動検出する。ツールのキーがない場合の扱いは未確認 | 実測時にキーを明示した状態で確かめる |
| 10 | `apply_tool_descriptions()` | pkg の README・CHANGELOG: パラメーターの説明も反映する | pkg 1.0.0b1 のコード: 関数の説明だけ書き換える | コードが正 |
| 11 | `compose_instructions()` とスキル本文 | 実行: スキルは load_config() 経由で指示に追加される | pkg のコード: 名前と説明の一覧を足すだけで本文は入らない。ローカル読み込みでは `config.skills` は空（`skills_dir` だけ）で、サンプルの main.py は `load_skills_from_dir()` を呼ばない | ベースラインのプロンプトにスキルが入らない可能性。実測で確かめる |
| 12 | 拡張機能の名前と版 | データ・実行: `azure.ai.agents` 1.0.0-beta.22 以上 | QS: `microsoft.foundry` | `microsoft.foundry` 1.3.0 は `azure.ai.agents` 1.3.0 などを束ねるメタパッケージ。`azure.ai.evaluations` は含まない |
| 13 | 提供状況 | B1202: GA 済み | QS: 許可リストが必要。サンプル README: limited preview、申込フォーム。B0602: public preview | 作者のサブスクリプションでは見積もりもジョブも通った（許可リストに載っているかどうかは見えない） |
| 14 | `init` のフラグ | サンプル README・B0807: `-m` | QS: `-t` | help: `--manifest / -m is deprecated` |
| 15 | judge の採点 | 概要: eval model は二値のスコアを返す | データ: rubric 評価器は重み付きの複数観点。B1202: 合成スコアは合格率ではない | Run A の実測: `task_adherence` は 0/1（閾値 1）。行の `criteria` は 4 つそれぞれ 0〜1 の段階で採点され、行の合成スコアは 5 つの平均。`task_adherence` の入力は `system_message`（空）・`query`・`response` だけで、正解・criteria・ツール呼び出しは渡らなかった |
| 16 | 反省役が見る範囲 | 概要: データセット全体を見て推論する | B0807: 少数の事例で試す。B0901: Mathbot の plain 版では score・依頼・最終回答だけ | Run A の実測: 候補に現れた受付番号は、どれもその候補の screening の 3 行の依頼文のものだった（エージェントの回答には出ていない番号）。ツールの返り値・正解・criteria の目印は候補に現れなかった |
| 17 | 事前見積もり | 費用: ホスト型はポータルに事前見積もりが出ない | SDK: `agent_optimization_jobs:estimate`（ジョブを作らずに呼び出し回数と費用の幅を返す） | ホスト型でも API は応答した。費用は費用ページの式と同じ固定トークン数（エージェント 2,000/400、採点 3,000/120、反省 6,000/2,000）と Global Standard の単価から出ている（DataZone の採点役でも Global の単価） |
| 18 | サンプルの azure.yaml | QS: azd 1.37.0 以上 | サンプル: `azd >=1.27.1`、`azure.ai.agents >=1.0.0-beta.9`。gpt-5.4 の version が `2025-04-14`（Learn のモデル表では `2026-03-05`） | — |
| 19 | 最良候補の印 | 概要: ★ | 実行: アスタリスク（*） | 表記ゆれ |
| 20 | `codeConfiguration.entryPoint` | [ソースからのデプロイ](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/deploy-hosted-agent-code): `- python` / `- main.py` のリスト | [azure.yaml の書き方](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/author-azure-yaml)・[azure.yaml リファレンス](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/azure-yaml-reference)・サンプル: ファイル名 1 つの文字列 | `azure.ai.agents` 1.3.0 ではリストだと `azd provision --preview` がスキーマ検証で失敗する。文字列が正 |
| 21 | `--config` の `target_configuration` | help: azd プロジェクト内ではデプロイ済みエージェントの名前と版がリクエストの target を置き換える | CLI のコード（`optimize_config.go`）: agent / prompt 最適化では、ファイルに `type: foundry_agent` と `name` がないと `target_configuration must name a foundry_agent` で止まる。未知のキーも拒否 | ファイルにも target が必要（置き換えはその後） |
| 22 | `temperature` | pkg: metadata.yaml の `temperature` も候補 JSON の `temperature` も読む | CLI: 投入時に `.agent_configs/baseline/metadata.yaml` を 4 項目（model・instruction_file・skill_dir・tool_file）で書き直す（`writeBaselineConfig`）。API のベースライン設定にも `temperature` の欄はない | Run A の実測: ローカルの `temperature: 0` は投入時に消え、配られた設定にも載らず、最適化中のエージェントはモデルの既定値で動いた |
| 23 | `azd ai eval init` と azure.yaml | help: Existing entries are never replaced | 実行: 既存の項目の値は保つが、azure.yaml 全体を書き直す（インデント 4、キーをアルファベット順、コメントはすべて消える） | 値は保たれる。コメントは消える（手で戻した） |
| 24 | 最適化の対象の自動選択 | 概要・実行: ホスト型では `instructions.md`・`skills/`・`tools.json` があれば対象が自動で有効になる | CLI のコード（`optimize.go`）: ベースラインから対象を導く処理（`DeriveTargetAttributes`）は対話モードで設定を確認したときだけ動く。`--no-prompt` では対象を送らず、サービスの自動判定に任せる | Run B の実測（`--eval`・`--no-prompt`）: ベースラインにスキル 2 つとツール 5 つを送ったが、作られたジョブの対象は `instructions` だけ |
| 25 | 変更の理由 | SDK: 候補に `rationale` と付属ファイル（例: `trace_analysis`）が付く | — | Run A の実測: 3 候補とも `rationale` は空、`results.json` の `optimizationReasoning` は null。付属ファイルは `config.json` と `results.json` だけ |
| 26 | 全件評価の行 | 費用: 候補ごとに同じデータセットの全行で評価する。GEPA 論文: 受理した候補はパレート集合の全件で評価する | — | 実測（`data/derived/<run>/candidates.json` の `full_evaluation`）: 候補を生んだ screening の行と同じ番号の行が全件評価から外れた。Run A の候補 1（screening: train-21/05/03）は val-03/05、候補 2（train-09/02/14）は val-02/09 が外れ、候補 3（train-25/25/14）は 12 行すべて。Run B の候補（train-19/07/06）は train-06/07/19 が外れた。行には `name` があり名前は違うので、行を位置で扱っていると考えられる。外れた候補の `avgScore`（0.570、0.666、0.534）は評価した行の平均（0.539、0.687、0.519）と合わない。全件の行数で割った平均とみると、外れた行の分の値が足されているが、ベースラインの値ではない（screening の値と考えると説明がつくが、screening の基準の点数が取れないので確かめられない）。同じ行で比べると、Run B の候補 0.519 に対しベースライン 0.522 |

## コードを読んで分かったこと（記事で「コード上の記述」として扱う）

- `load_config()` の解決順: `OPTIMIZATION_CONFIG` → `OPTIMIZATION_CANDIDATE_ID` + `OPTIMIZATION_RESOLVE_ENDPOINT`（`{endpoint}/candidates/{id}/config`、api-version `2025-11-15-preview`、取得した設定を `.agent_configs/<id>/` に書き出す）→ ローカル（`<dir>/<candidate_id>/`、なければ `baseline/`）→ `None`
- Resolver の取得に失敗すると `ValueError` が上がり、起動が止まる
- `.agent_configs/<candidate_id>/` がないと、警告を出すだけでベースラインを読む
- GitHub main の未リリース版は Resolver の呼び出しに `x-ms-optimization-agent-name` / `-version` ヘッダーを付ける（値は `FOUNDRY_AGENT_NAME` / `FOUNDRY_AGENT_VERSION`）
- SDK の候補の状態: `generating`（変更の提案と screening）→ `evaluating`（受理された候補の full evaluation）→ `completed`
- 終了理由: `completed`、`budget_exhausted`（評価呼び出しの予算切れ）、`candidate_screening_stalled`（screening 不合格の連続）
- `validation_set` は full evaluation 用の held-out セット。省略すると training が兼ねる（500 行まで）
- CLI のリクエスト型には `candidate_screening_data_sample_size`、`max_consecutive_failed_candidate_screens`、`training_split_ratio` がある。ジョブの GET には `activity_progress`（作業の記録）が付く
- ホスト型のセッションは VM で分離されたサンドボックスごとに課金され、アイドルのまま止まるまで（既定 900 秒、120〜14,400 秒）の時間も課金対象
