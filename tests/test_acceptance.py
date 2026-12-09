"""受け入れテスト（ATDD 外側ループ）— T3 で固定、実装エージェントは修正禁止。

受け入れ基準（2026-12-10 うてな承認、T2 フィージビリティ反映済み）:
1. プラグインを入れたら vox list に irodori が出て、vox --doctor で状態が分かる
   → ここでは entry-point 経由の発見（ConnectorFactory）を固定する。
     vox CLI 側の表示は vox4ai repo の責務。
2. vox save で再生可能な WAV ができる（無音でない、長さが妥当）
   → 実エンジン確認は test_acceptance_integration.py。ここでは契約を確認する。
3. voice caption / style caption をパラメータで渡せる。タグ入りテキストがそのまま通る
4. モデルや speech.cpp バイナリが無いとき is_available が False で、
   理由の分かるエラーになる。ハングしない、例外で落ちない
5. 空文字・記号・長文で落ちない。タイムアウトが効く
   （空文字は TTSRequest の min_length=1 で弾かれるため、記号・長文で確認）
6. speed 指定が効く（T2 で speech.cpp --speed 0.25-4 を実測確認済み）

契約として固定する公開インターフェース:
- パッケージ tts_plugin_irodori、クラス IrodoriConnector、ENGINE_NAME = "irodori"
- コンストラクタ: IrodoriConnector(model_path=..., speech_bin=..., timeout=...)
  （いずれも省略可。デフォルト値は実装側の裁量だが README に明記すること）
- extra パラメータ: voice_caption / instructions / seed / steps
- pitch / volume: speech.cpp に対応オプションが無い。指定されても落ちないこと
  （無視するか後処理するかは実装側の裁量、README に明記すること）

実エンジンは遅い（RTFx 約0.04）ため、ここでは speech.cpp のスタブ
（argv を記録し、48kHz WAV を書く偽バイナリ）相手に契約を確認する。
"""

import io
import json
import os
import stat
import time
import wave
from pathlib import Path

import pytest

from tts_plugin_bridge import ConnectorFactory, TTSRequest
from tts_plugin_irodori.connector import IrodoriConnector

STUB_SCRIPT = r"""#!/usr/bin/env python3
import json, math, os, struct, sys, time, wave

argv = sys.argv[1:]
record = os.environ.get("STUB_ARGV_FILE")
if record:
    with open(record, "w") as f:
        json.dump(argv, f)

sleep = float(os.environ.get("STUB_SLEEP", "0"))
if sleep:
    time.sleep(sleep)

if os.environ.get("STUB_FAIL"):
    print("speech: io: cannot open model; check the path", file=sys.stderr)
    sys.exit(1)

out = None
i = 0
while i < len(argv):
    if argv[i] == "-o" and i + 1 < len(argv):
        out = argv[i + 1]
        i += 2
    else:
        i += 1

rate = 48000
frames = rate // 2  # 0.5 秒
samples = b"".join(
    struct.pack("<h", int(16000 * math.sin(2 * math.pi * 440 * n / rate)))
    for n in range(frames)
)

def write_wav(f):
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples)

if out == "-":
    buf = __import__("io").BytesIO()
    write_wav(buf)
    sys.stdout.buffer.write(buf.getvalue())
elif out:
    write_wav(out)
else:
    print("speech: no output specified", file=sys.stderr)
    sys.exit(2)
"""


@pytest.fixture
def stub_env(tmp_path, monkeypatch):
    """偽 speech バイナリと偽モデルを用意し、argv 記録先を返す。"""
    stub = tmp_path / "speech"
    stub.write_text(STUB_SCRIPT)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF-dummy")
    argv_file = tmp_path / "argv.json"
    monkeypatch.setenv("STUB_ARGV_FILE", str(argv_file))
    monkeypatch.delenv("STUB_FAIL", raising=False)
    monkeypatch.delenv("STUB_SLEEP", raising=False)

    def make_connector(**kwargs):
        kwargs.setdefault("model_path", str(model))
        kwargs.setdefault("speech_bin", str(stub))
        return IrodoriConnector(**kwargs)

    def recorded_argv():
        return json.loads(argv_file.read_text())

    return make_connector, recorded_argv, tmp_path


def parse_wav(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as w:
        return {
            "channels": w.getnchannels(),
            "sampwidth": w.getsampwidth(),
            "rate": w.getframerate(),
            "frames": w.getnframes(),
            "raw": w.readframes(w.getnframes()),
        }


# --- 基準1: 発見できる -------------------------------------------------------

def test_engine_name_and_supported_params():
    assert IrodoriConnector.ENGINE_NAME == "irodori"
    params = IrodoriConnector().get_supported_params()
    for expected in ("speed", "voice_caption", "instructions"):
        assert expected in params


def test_factory_discovers_irodori():
    assert "irodori" in ConnectorFactory.list_available()


# --- 基準4: is_available が嘘をつかない --------------------------------------

async def test_is_available_true_when_binary_and_model_present(stub_env):
    make_connector, _, _ = stub_env
    assert await make_connector().is_available() is True


async def test_is_available_false_when_model_missing(stub_env):
    make_connector, _, tmp_path = stub_env
    connector = make_connector(model_path=str(tmp_path / "no-such.gguf"))
    assert await connector.is_available() is False


async def test_is_available_false_when_binary_missing(stub_env):
    make_connector, _, tmp_path = stub_env
    connector = make_connector(speech_bin=str(tmp_path / "no-such-speech"))
    assert await connector.is_available() is False


# --- 基準2: 合成契約（スタブ相手） -------------------------------------------

async def test_synthesize_returns_playable_wav(stub_env):
    make_connector, _, _ = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is True
    assert resp.audio_data
    info = parse_wav(resp.audio_data)
    assert info["rate"] == 48000
    assert info["channels"] == 1
    assert info["frames"] > 0
    # 無音でない
    assert any(b != 0 for b in info["raw"])
    # duration_sec が WAV の長さと合う（スタブは 0.5 秒）
    assert resp.duration_sec is not None
    assert abs(resp.duration_sec - 0.5) < 0.1


async def test_synthesize_stream_yields_wav_bytes(stub_env):
    make_connector, _, _ = stub_env
    chunks = [
        chunk
        async for chunk in make_connector().synthesize_stream(
            TTSRequest(text="こんにちは")
        )
    ]
    data = b"".join(chunks)
    assert data.startswith(b"RIFF")
    assert len(data) > 44


# --- 基準3: caption / instructions / タグ ------------------------------------

async def test_voice_caption_and_instructions_passed(stub_env):
    make_connector, recorded_argv, _ = stub_env
    req = TTSRequest(
        text="明日の東京は晴れです",
        extra={
            "voice_caption": "落ち着いた低い声の中年男性",
            "instructions": "穏やかに、ゆっくりと",
            "seed": 7,
            "steps": 20,
        },
    )
    resp = await make_connector().synthesize(req)
    assert resp.success is True
    argv = recorded_argv()
    assert "--voice-caption" in argv
    assert argv[argv.index("--voice-caption") + 1] == "落ち着いた低い声の中年男性"
    assert "--instructions" in argv
    assert argv[argv.index("--instructions") + 1] == "穏やかに、ゆっくりと"
    assert "--seed" in argv
    assert argv[argv.index("--seed") + 1] == "7"
    assert "--steps" in argv
    assert argv[argv.index("--steps") + 1] == "20"


async def test_tags_in_text_pass_through_verbatim(stub_env):
    make_connector, recorded_argv, _ = stub_env
    text = "[calm, measured narration]晴れです。<whisper>内緒です。</whisper>"
    resp = await make_connector().synthesize(TTSRequest(text=text))
    assert resp.success is True
    assert text in recorded_argv()


# --- 基準6: speed -------------------------------------------------------------

async def test_speed_passed_to_engine(stub_env):
    make_connector, recorded_argv, _ = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは", speed=2.0))
    assert resp.success is True
    argv = recorded_argv()
    assert "--speed" in argv
    assert float(argv[argv.index("--speed") + 1]) == pytest.approx(2.0)


async def test_speed_below_engine_minimum_is_clamped(stub_env):
    """bridge の下限 0.1 は speech.cpp の下限 0.25 未満なのでクランプする。"""
    make_connector, recorded_argv, _ = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは", speed=0.1))
    assert resp.success is True
    argv = recorded_argv()
    assert float(argv[argv.index("--speed") + 1]) == pytest.approx(0.25)


# --- 基準4・5: 失敗系 ---------------------------------------------------------

async def test_engine_failure_returns_readable_error(stub_env, monkeypatch):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("STUB_FAIL", "1")
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is False
    assert resp.error
    assert "cannot open" in resp.error


async def test_missing_model_returns_readable_error(stub_env):
    make_connector, _, tmp_path = stub_env
    connector = make_connector(model_path=str(tmp_path / "no-such.gguf"))
    resp = await connector.synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is False
    assert resp.error
    assert "no-such.gguf" in resp.error or "model" in resp.error.lower()


async def test_missing_binary_returns_readable_error(stub_env):
    make_connector, _, tmp_path = stub_env
    connector = make_connector(speech_bin=str(tmp_path / "no-such-speech"))
    resp = await connector.synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is False
    assert resp.error
    assert "no-such-speech" in resp.error or "speech" in resp.error.lower()


async def test_timeout_is_enforced(stub_env, monkeypatch):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("STUB_SLEEP", "10")
    connector = make_connector(timeout=1)
    start = time.monotonic()
    resp = await connector.synthesize(TTSRequest(text="こんにちは"))
    elapsed = time.monotonic() - start
    assert resp.success is False
    assert resp.error
    assert "timeout" in resp.error.lower() or "タイムアウト" in resp.error
    assert elapsed < 8


async def test_symbol_only_and_long_text_do_not_crash(stub_env):
    make_connector, _, _ = stub_env
    connector = make_connector()
    resp = await connector.synthesize(TTSRequest(text="♪♪♪"))
    assert resp.success is True
    resp = await connector.synthesize(TTSRequest(text="あ" * 500))
    assert resp.success is True


async def test_pitch_and_volume_do_not_crash(stub_env):
    """speech.cpp に対応オプションが無いパラメータでも落ちない。"""
    make_connector, _, _ = stub_env
    req = TTSRequest(text="こんにちは", pitch=1.2, volume=0.5)
    resp = await make_connector().synthesize(req)
    assert resp.success is True
