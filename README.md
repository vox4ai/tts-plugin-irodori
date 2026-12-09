# tts-plugin-irodori

Irodori-TTS v5 Small（Aratako、MIT）を speech.cpp の GGUF 経路でローカル合成する
tts-plugin-bridge 用コネクタ。エンジン名は `irodori`。

- モデル: [sakasegawa/Irodori-TTS-v5-Small-GGUF](https://huggingface.co/sakasegawa/Irodori-TTS-v5-Small-GGUF)
  （`Irodori-TTS-1.3B-v5-Q4_K.gguf` で確認済み）
- 実行系: [speech.cpp](https://github.com/nyosegawa/speech.cpp) 0.15.0 以上。
  コネクタは `speech tts <model> -o - --voice none ...` をサブプロセスで呼び、
  stdout の WAV（48kHz / 16bit / mono）を受け取る
- CPU 合成は遅い（開発 VM 実測 RTFx 約 0.04、短文 1 文で約 90 秒）。
  タイムアウトのデフォルトは 900 秒

## 設定

コンストラクタ引数はいずれも省略可。

| 引数 | デフォルト |
|---|---|
| `model_path` | 環境変数 `IRODORI_MODEL`、無ければ `models/Irodori-TTS-1.3B-v5-Q4_K.gguf`（CWD 相対）。speech.cpp のカタログ名（例 `irodori-tts-v5:q4_k`）も可 |
| `speech_bin` | 環境変数 `SPEECH_CPP_BIN`、無ければ PATH の `speech`、それも無ければ `~/.local/bin/speech` |
| `timeout` | 900 秒 |

モデルファイルとバイナリは git に入れない。`models/` に GGUF を置くか、
`IRODORI_MODEL` / `model_path` で場所を指定する。

## パラメータ

| パラメータ | 扱い |
|---|---|
| `speed` | speech.cpp `--speed` へ渡す。エンジン範囲 0.25–4.0 にクランプ（bridge の下限 0.1 は 0.25 になる） |
| `pitch` / `volume` | speech.cpp に対応オプションが無いため**無視する**（エラーにはしない） |
| `extra["voice_caption"]` | 声の説明文 → `--voice-caption` |
| `extra["instructions"]` | 話し方の説明文 → `--instructions` |
| `extra["seed"]` | `--seed` |
| `extra["steps"]` | `--steps`（エンジンデフォルト 40。下げると速くなるが品質は未検証） |

テキスト内のタグ（`[calm, measured narration]...`、`<whisper>...</whisper>` 等）は
そのままエンジンへ渡る。

## 失敗時の振る舞い

`synthesize` は例外を投げず、`success=False` と理由の分かる `error` を返す。

- バイナリが無い / 実行できない、モデルファイルが無い: パスを含むエラー
- エンジンが非ゼロ終了: exit code と stderr を含むエラー
- タイムアウト: プロセスを kill して timeout エラー
- 出力が WAV でない / 空: その旨のエラー

`is_available()` はバイナリの存在＋モデルファイルの存在で判定する
（カタログ名指定の場合はモデルの解決を speech.cpp に任せるため True 側に倒す）。

## 注意

- 公式ランタイムが入れる SilentCipher 透かしは speech.cpp 経路では入らない
- モデルの倫理制限（無断の声のなりすまし禁止）に従うこと

## 開発

```sh
task test   # UT + 受け入れテスト（speech.cpp スタブ相手）
task e2e    # 実エンジン統合テスト（モデルと speech が必要、約1.5分）
task ci     # ruff + test
```
