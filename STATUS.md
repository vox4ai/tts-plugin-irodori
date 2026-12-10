# 状態まとめ: ATDD プロセス初回サイクルと tts-plugin-irodori

2026-12-10 時点のスナップショット。作成: みゅ（設計 + PM/PL + レポートライン）。

**一言で**: ATDD の考え方を取り入れた開発プロセスを設計し、その最初の題材として
Irodori-TTS v5 Small の vox4ai エンジン（ローカル GGUF / speech.cpp 経路）を
2機最小構成で一巡させた。コネクタは動作し、独立検証で合格。残りは vox CLI への
配線と push/PR の判断。

## 1. 背景

- きっかけはレバテックLAB の記事「AI時代もUnit Testは必要なのか？ E2E Testとの
  使い分けと新しいテスト設計」（2026-12-09）。要点は ATDD の二重ループ
  （外側=受け入れテストで価値の方向、内側=Unit Test で部品のガードレール）と
  「実装する AI にテストを直させない」という運用ルール。
- うてなの開発は TDD by t_wada + e2e test で、構造は二重ループに似るが
  受け入れ先行の順番ではない。合意した認識: 順番そのものより
  「テストが実装に合わせて書かれていないこと」と「方向の確認が外化されていること」が本質。
  実装を AI に任せるほど、受け入れ基準を実行可能な形で先に固定する価値が上がる。
- 最初の題材は、2026-12-07 に公開された Irodori-TTS v5 Small（Aratako、MIT、
  1.19B、日本語 TTS。声と話し方を別々の説明文で指定でき、テキスト内タグで
  抑揚・間・ささやきを付けられる）を vox4ai のエンジンとして追加すること。
  経路は3択（HelloCloud API / ローカル GGUF / 公式 Python GPU 前提）から
  **ローカル GGUF（speech.cpp）** をうてなが選択。

## 2. プロセス設計

### 登場人物（このVMで2機の最小構成）

| 役割 | 担当 | 責務 |
|---|---|---|
| プロダクトオーナー | うてな | 受け入れ基準の承認、テスト修正可否の最終判断、マージ判断 |
| 設計 + PM/PL + レポート | みゅ | 設計、受け入れ基準と受け入れテストの作成・固定、beads 起票、独立検証と報告 |
| 実装 | 実装エージェント（サブエージェント） | チケットを読んで TDD で実装。UT は書くが受け入れテストには触れない |

検証専任は置かず、独立性は「実施とレポートを実装者と分ける」ことで担保する。

### ルール

- **テスト修正禁止**: 実装 AI は UT/e2e を修正・削除・skip 追加しない。
  テストが間違っていると思ったら、直さず beads コメントで申告のみ。
  修正の判断と実施は別ライン（人間か別セッション）、テスト修正コミットは
  実装コミットと混ぜない。緩める方向（期待値書き換え、アサーション削除、
  skip 追加）は特に厳しく扱う。
- **初期作成**: 受け入れテストは実装前に書いてコミットし固定する。
  UT は実装者が書いてよいが、テストリストを先に表に出し、Red 確認後に実装。
  テストは実装詳細でなく振る舞いに対して書く。
- **実施・レポートの独立**: 「テスト通りました」を実装 AI の自己申告にしない。
  実行は go-task CI、レポートはその結果を正とし、「テスト自体に変更があったか」を
  必ず含める。

### 道具

- **beads (br)**: やり取りの置き場。設定ファイルはコミットせず、JSONL は使わず
  SQLite のみ（sync の auto_flush / auto_import / history を全部オフ）。
  依存管理はきっちりやらず、チケットに指示文を書いて「チケットを読んで作業」運用。
- **go-task**: CI を小さく回す。参考は agmsg-viewer の Taskfile。
  `task test` / `task e2e` / `task lint` / `task ci`（ci = lint + test。
  e2e は環境依存のため分離）。

## 3. 経緯（T1〜T5）

チケットは beads に4枚（T2〜T5）。T1 はみゅの準備作業。

### T1 環境セットアップ（みゅ）

- br 0.7.6（beads_rust）/ go-task 3.55.0 / speech.cpp 0.15.0 を導入。
  全部リリースアーカイブ＋チェックサム照合で入れた（install スクリプト不使用）。
  speech.cpp は Irodori GGUF が要求する 0.15.0 以上に更新（旧 0.9.3 も残置）。
- 新規 repo `tts-plugin-irodori` を vox4ai 兄弟レイアウト
  （`~/workspace/vox4ai-work/repos/`）に作成、beads 初期化、チケット起票。

### T2 フィージビリティ（実装エージェント）

- GGUF モデル sakasegawa/Irodori-TTS-v5-Small-GGUF の Q4_K（1.11GB）を
  sha256 照合のうえ `models/` に配置（git 外）。
- 結論: ブロッカーなし。このVMのCPU（4コア）で実合成できるが遅い。
  短文1文（3.40秒の音声）で合計約92秒、RTFx 約0.04、ピーク RSS 約1.33GB。
  caption+タグ入り2文（7.76秒）では合成314秒。
- CLI 仕様: `speech tts MODEL -o FILE|-`、出力 48kHz / 16bit / mono WAV。
  voice caption は `--voice-caption`、style caption は `--instructions`、
  タグはテキスト内にそのまま、参照音声は不要（`--voice none` 必須）。
  最大60秒/リクエスト。pitch/volume 相当は無し。
  エラーは exit code（モデル無し=1、未知フラグ=2、最長尺打ち切り=3）＋読める stderr。
- **speed は可**: `--speed` 0.25〜4。2.0 指定で音声長が約半分になることを実測。
  → 受け入れ基準6は「speed 対応」で確定。

### T3 受け入れテスト作成・固定（みゅ）

承認済み受け入れ基準をテスト化し、実装前にコミット `be76585` で固定。

1. プラグインを入れたら `vox list` に irodori が出て、`vox --doctor` で状態が分かる
   → ここでは entry-point 経由の発見（ConnectorFactory）を固定。
   vox CLI 側の表示は vox4ai repo の責務とした。
2. `vox save` で再生可能な WAV ができる（無音でない、長さが妥当）
   → 実エンジン1ケース（短文、約1.5分）で確認。モデル/バイナリ無しは skip。
3. voice caption / style caption をパラメータで渡せる。タグ入りテキストがそのまま通る
4. モデルやバイナリが無いとき `is_available` が False で、理由の分かるエラーになる。
   ハングしない、例外で落ちない
5. 空文字・記号・長文で落ちない。タイムアウトが効く
   （空文字は TTSRequest の min_length=1 で弾かれるため記号・長文で確認）
6. speed 指定が効く（下限 0.1 → エンジン下限 0.25 へのクランプ含む）

構成は2ファイル。`tests/test_acceptance.py` は speech.cpp スタブ
（argv を記録し 48kHz WAV を書く偽バイナリ）相手の契約テスト17件。
`tests/test_acceptance_integration.py` は実エンジン1件。

設計判断として固定した公開契約:

- パッケージ `tts_plugin_irodori`、クラス `IrodoriConnector`、
  `ENGINE_NAME = "irodori"`、entry-point 登録。
- コンストラクタ `IrodoriConnector(model_path=..., speech_bin=..., timeout=...)`
  （省略可、デフォルト値は実装裁量だが README 明記）。
- extra パラメータ: `voice_caption` / `instructions` / `seed` / `steps`。
- pitch / volume: speech.cpp に対応が無いため「指定されても落ちない」だけ固定し、
  無視/後処理は実装裁量・README 明記。
- pyproject.toml は足場としてみゅが用意。拡張は可、entry-point と
  パッケージ名の変更は不可。

### T4 コネクタ実装（実装エージェント）

- UT テストリスト（15件）を実装前に beads へ提示してから TDD。
  コミットは UT（Red）`5f28a9e` → UT追加 `b95f198` → 実装 `696bd35` と分離。
- 実装: speech.cpp をサブプロセス実行
  （`speech tts <model> -o - --voice none --speed <0.25–4.0クランプ>
  [--voice-caption/--instructions/--seed/--steps] <text>`）、
  stdout の WAV を受領。タグ入りテキストは素通し。
- デフォルト: model_path は環境変数 `IRODORI_MODEL` →
  `models/Irodori-TTS-1.3B-v5-Q4_K.gguf`（カタログ名指定も可）、
  speech_bin は `SPEECH_CPP_BIN` → PATH → `~/.local/bin/speech`、
  timeout 900秒。pitch/volume は無視（README 明記）。
- 失敗系は例外を投げず `success=False` + 読める error
  （パス入り / exit code + stderr / timeout kill / 壊れた WAV）。
- README.md、Taskfile.yml、uv.lock を追加。push なし。

### T5 検証レポート（みゅ、独立ライン）

実装者の自己申告に依らず、自分で実施した結果:

- `task ci`（lint + UT + 受け入れスタブ）: **32 passed**、ruff 通過。
  ホスト上で実行（uv 0.13.13 をチェックサム検証付きで導入し、
  go-task から回せるようにした。Python 3.12.3）。
- `task e2e`（実エンジン）: **1 passed**、85.8秒。
- **テスト変更 diff: 受け入れテスト2ファイルは固定コミット `be76585` から
  実装完了時点（`696bd35`）まで無変更**。実装エージェントはテストに触れていない。
- UT テストリストの事前提示、コミット分離も確認。

## 4. 申告事項と判断

1. **WAV ヘッダのプレースホルダ問題**（実装エージェントが統合テストで発見）:
   speech.cpp は stdout がパイプだと WAV ヘッダのサイズ欄がプレースホルダ
   （data size 0xFFFFFFFE）のまま返り、duration が約44739秒になる。
   受け入れテストの誤りではなく実装で吸収すべき問題と判断され、
   コネクタで WAV を再構築して正規化（UT追加→実装の順）。判断は妥当。
   ファイル出力では起きない。
2. **受け入れテストの lint 指摘**（未使用 import 等4件）:
   実装エージェントは修正禁止のため触れず申告のみ。テスト作成者（みゅ）が
   別ラインで import 整理のみ修正し、別コミット `1eb89f8` とした。
   アサーションは無変更、修正後 `task ci` 再実行で 32 passed 確認済み。
   例外手続きの実例。
3. **実行環境**: ホストに uv が無く、実装時は python:3.13-slim chroot 内で実行。
   T5 で uv をホストへ導入したので、今後は `task ci` がホストで直接回る。
4. **git identity**: repo ローカルに設定してコミット（問題なし）。

## 5. 成果物の現状

```
tts-plugin-irodori/
├── README.md                  # 使い方・デフォルト・失敗時振る舞い・注意
├── STATUS.md                  # この文書
├── Taskfile.yml               # test / e2e / lint / ci
├── pyproject.toml             # entry-point: irodori
├── uv.lock
├── tts_plugin_irodori/
│   ├── __init__.py
│   └── connector.py           # IrodoriConnector
├── tests/
│   ├── test_acceptance.py             # 受け入れ（スタブ契約、17件、固定済み）
│   ├── test_acceptance_integration.py # 受け入れ（実エンジン、1件、固定済み）
│   └── test_connector.py              # UT（実装者作成、15件）
├── models/                    # GGUF（git 外、1.11GB）
└── .beads/                    # beads DB（git 外、SQLite のみ）
```

コミット履歴（push なし、ローカルのみ）:

| コミット | 内容 |
|---|---|
| `376e95e` | chore: initial .gitignore |
| `be76585` | test: 受け入れテスト固定（実装前） |
| `5f28a9e` | test: UT（TDD Red） |
| `b95f198` | test: WAV ヘッダ正規化の UT 追加 |
| `696bd35` | feat: コネクタ実装 + README + Taskfile |
| `1eb89f8` | test: 受け入れテストの lint 修正（import のみ） |

手元で回すコマンド（`~/.local/bin` は PATH に無いので注意）:

```sh
cd ~/workspace/vox4ai-work/repos/tts-plugin-irodori
PATH="$HOME/.local/bin:$PATH" ~/.local/bin/task ci    # lint + UT + 受け入れ（約3秒）
PATH="$HOME/.local/bin:$PATH" ~/.local/bin/task e2e   # 実エンジン（約86秒）
~/.local/bin/br list                                   # チケット一覧（全件クローズ済み）
```

## 6. 残課題・次の判断

- **vox CLI への配線**: vox4ai repo の依存に tts-plugin-irodori を追加し、
  `vox list` / `vox --doctor` / `vox save -e irodori` の実地確認。
  受け入れ基準1の CLI 側はここで完結する。デフォルトエンジン不一致
  （skill-lib は piperplus ハードコード、CLI README は edgetts）の既存問題と
  合わせて扱うかも判断材料。
- **push / PR の届け方**: 新規 repo として vox4ai org に作るか。
  2026-10-28 の既存9 repo 依存更新（作業コピー内、未 push）と合わせて判断。
  いつもの分担（push はうてなの PC から、PR はコネクタ経由）が候補。
- **合成速度**: 短文で約86秒（RTFx 約0.04）。steps 低減（デフォルト40）の
  品質影響は未検証。実用面の検討事項で、受け入れ基準の範囲外。
- **透かし**: 公式ランタイムが入れる SilentCipher 透かしは speech.cpp 経路では
  入らない。モデルの倫理制限（無断の声のなりすまし禁止）には従う。
- **プロセスの次**: 今回は2機最小構成で一巡した。検証専任を分けるか、
  beads の依存管理をもう少し使うか、ADE（agmsg × beads）側へ寄せるかは、
  次の題材で判断。
