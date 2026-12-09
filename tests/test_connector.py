"""IrodoriConnector の単体テスト（実装エージェント作成、振る舞いベース）。

受け入れテスト（test_acceptance.py）が契約を固定しているため、ここでは
デフォルト解決・argv 構築の細部・異常系の振る舞いを確認する。
speech.cpp はスタブ（argv 記録 + 48kHz WAV 生成）で代替する。
"""

import json
import os
import stat

import pytest
from tts_plugin_bridge import TTSRequest

from tts_plugin_irodori.connector import IrodoriConnector

STUB_SCRIPT = r"""#!/usr/bin/env python3
import io, json, math, os, struct, sys, wave

argv = sys.argv[1:]
record = os.environ.get("STUB_ARGV_FILE")
if record:
    with open(record, "w") as f:
        json.dump(argv, f)

exit_code = int(os.environ.get("STUB_EXIT", "0"))
if exit_code:
    print("speech: truncated at maximum duration", file=sys.stderr)
    sys.exit(exit_code)

if os.environ.get("STUB_PLACEHOLDER_HEADER"):
    # speech.cpp writing to a pipe cannot seek back to fix the WAV header,
    # so chunk sizes stay at placeholder values.
    rate = 48000
    frames = rate // 4
    samples = b"\x00\x40" * frames
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples)
    data = bytearray(buf.getvalue())
    data[4:8] = (0xFFFFFFFF).to_bytes(4, "little")
    data[40:44] = (0xFFFFFFFE).to_bytes(4, "little")
    sys.stdout.buffer.write(bytes(data))
    sys.exit(0)

if os.environ.get("STUB_GARBAGE"):
    sys.stdout.buffer.write(b"this is not a wav file")
    sys.exit(0)

rate = 48000
frames = rate // 4
samples = b"".join(
    struct.pack("<h", int(12000 * math.sin(2 * math.pi * 330 * n / rate)))
    for n in range(frames)
)
buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(rate)
    w.writeframes(samples)
sys.stdout.buffer.write(buf.getvalue())
"""


@pytest.fixture
def stub_env(tmp_path, monkeypatch):
    stub = tmp_path / "speech"
    stub.write_text(STUB_SCRIPT)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF-dummy")
    argv_file = tmp_path / "argv.json"
    monkeypatch.setenv("STUB_ARGV_FILE", str(argv_file))
    for var in ("STUB_EXIT", "STUB_GARBAGE", "STUB_PLACEHOLDER_HEADER", "IRODORI_MODEL", "SPEECH_CPP_BIN"):
        monkeypatch.delenv(var, raising=False)

    def make_connector(**kwargs):
        kwargs.setdefault("model_path", str(model))
        kwargs.setdefault("speech_bin", str(stub))
        return IrodoriConnector(**kwargs)

    def recorded_argv():
        return json.loads(argv_file.read_text())

    return make_connector, recorded_argv, tmp_path


# --- 1. デフォルト解決 -------------------------------------------------------

async def test_default_model_path_from_env(stub_env, monkeypatch):
    make_connector, _, tmp_path = stub_env
    monkeypatch.setenv("IRODORI_MODEL", str(tmp_path / "model.gguf"))
    connector = make_connector(model_path=None)
    assert await connector.is_available() is True


async def test_default_model_path_missing_file_is_unavailable(
    stub_env, monkeypatch, tmp_path
):
    make_connector, _, _ = stub_env
    monkeypatch.chdir(tmp_path)  # models/ が無い場所
    connector = make_connector(model_path=None)
    assert await connector.is_available() is False


async def test_default_speech_bin_from_env(stub_env, monkeypatch, tmp_path):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("SPEECH_CPP_BIN", str(tmp_path / "speech"))
    connector = make_connector(speech_bin=None)
    assert await connector.is_available() is True


async def test_default_speech_bin_missing_is_unavailable(
    stub_env, monkeypatch, tmp_path
):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("SPEECH_CPP_BIN", str(tmp_path / "no-such-speech"))
    connector = make_connector(speech_bin=None)
    assert await connector.is_available() is False


# --- 2・3・4. argv 構築 ------------------------------------------------------

async def test_argv_shape_and_text_last(stub_env):
    make_connector, recorded_argv, tmp_path = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="テストです"))
    assert resp.success is True
    argv = recorded_argv()
    assert argv[0] == "tts"
    assert argv[1] == str(tmp_path / "model.gguf")
    assert argv[argv.index("-o") + 1] == "-"
    assert argv[argv.index("--voice") + 1] == "none"
    assert argv[-1] == "テストです"


async def test_optional_flags_omitted_when_unset(stub_env):
    make_connector, recorded_argv, _ = stub_env
    req = TTSRequest(text="こんにちは", extra={"voice_caption": "", "unknown": 1})
    resp = await make_connector().synthesize(req)
    assert resp.success is True
    argv = recorded_argv()
    for flag in ("--voice-caption", "--instructions", "--seed", "--steps"):
        assert flag not in argv


async def test_speed_upper_range_passed_through(stub_env):
    make_connector, recorded_argv, _ = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは", speed=3.0))
    assert resp.success is True
    argv = recorded_argv()
    assert float(argv[argv.index("--speed") + 1]) == pytest.approx(3.0)


# --- 5. カタログ名モデル -----------------------------------------------------

async def test_catalog_name_model_is_available(stub_env):
    make_connector, _, _ = stub_env
    connector = make_connector(model_path="irodori-tts-v5:q4_k")
    assert await connector.is_available() is True


async def test_catalog_name_passed_to_engine(stub_env):
    make_connector, recorded_argv, _ = stub_env
    connector = make_connector(model_path="irodori-tts-v5:q4_k")
    resp = await connector.synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is True
    assert recorded_argv()[1] == "irodori-tts-v5:q4_k"


# --- 6・7. 異常系 ------------------------------------------------------------

async def test_garbage_output_is_readable_error(stub_env, monkeypatch):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("STUB_GARBAGE", "1")
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is False
    assert resp.error


async def test_engine_exit_3_is_readable_error(stub_env, monkeypatch):
    make_connector, _, _ = stub_env
    monkeypatch.setenv("STUB_EXIT", "3")
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is False
    assert "truncated" in resp.error


# --- 8・9・10. その他の振る舞い ----------------------------------------------

async def test_stream_yields_nothing_on_failure(stub_env, tmp_path):
    make_connector, _, _ = stub_env
    connector = make_connector(model_path=str(tmp_path / "no-such.gguf"))
    chunks = [c async for c in connector.synthesize_stream(TTSRequest(text="x"))]
    assert chunks == []


async def test_close_is_idempotent_and_context_manager(stub_env):
    make_connector, _, _ = stub_env
    async with make_connector() as connector:
        resp = await connector.synthesize(TTSRequest(text="こんにちは"))
        assert resp.success is True
    await connector.close()
    await connector.close()


async def test_metadata_contains_engine_and_sample_rate(stub_env):
    make_connector, _, _ = stub_env
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is True
    assert resp.metadata.get("engine") == "irodori"
    assert resp.metadata.get("sample_rate") == 48000
    assert os.path.isabs(resp.metadata.get("model", "")) or resp.metadata.get("model")


async def test_placeholder_wav_header_is_normalized(stub_env, monkeypatch):
    """パイプ出力でサイズ欄がプレースホルダの WAV でも長さが正しく返る。"""
    import io
    import wave

    make_connector, _, _ = stub_env
    monkeypatch.setenv("STUB_PLACEHOLDER_HEADER", "1")
    resp = await make_connector().synthesize(TTSRequest(text="こんにちは"))
    assert resp.success is True
    assert resp.duration_sec is not None
    assert abs(resp.duration_sec - 0.25) < 0.05
    with wave.open(io.BytesIO(resp.audio_data), "rb") as w:
        assert w.getnframes() == 48000 // 4
