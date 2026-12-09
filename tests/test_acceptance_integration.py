"""受け入れテスト（実エンジン）— T3 で固定、実装エージェントは修正禁止。

基準2「vox save で再生可能な WAV ができる（無音でない、長さが妥当）」の
実機確認。CPU 合成は遅い（短文1文で約1.5分、T2 実測）ため1ケースに絞る。

実行条件（揃わなければ skip）:
- モデル: 環境変数 IRODORI_MODEL、無ければ repo 直下 models/Irodori-TTS-1.3B-v5-Q4_K.gguf
- バイナリ: 環境変数 SPEECH_CPP_BIN、無ければ ~/.local/bin/speech、それも無ければ PATH の speech
"""

import io
import os
import shutil
import struct
import wave
from pathlib import Path

import pytest

from tts_plugin_bridge import TTSRequest
from tts_plugin_irodori.connector import IrodoriConnector

REPO_ROOT = Path(__file__).resolve().parent.parent


def find_model() -> Path | None:
    env = os.environ.get("IRODORI_MODEL")
    if env:
        p = Path(env)
        return p if p.exists() else None
    p = REPO_ROOT / "models" / "Irodori-TTS-1.3B-v5-Q4_K.gguf"
    return p if p.exists() else None


def find_speech_bin() -> str | None:
    env = os.environ.get("SPEECH_CPP_BIN")
    if env and Path(env).exists():
        return env
    local = Path.home() / ".local" / "bin" / "speech"
    if local.exists():
        return str(local)
    return shutil.which("speech")


MODEL = find_model()
SPEECH_BIN = find_speech_bin()

pytestmark = pytest.mark.skipif(
    MODEL is None or SPEECH_BIN is None,
    reason="Irodori GGUF model or speech.cpp binary not available",
)


async def test_real_synthesis_produces_audible_wav():
    connector = IrodoriConnector(model_path=str(MODEL), speech_bin=SPEECH_BIN)
    assert await connector.is_available() is True

    resp = await connector.synthesize(
        TTSRequest(text="こんにちは、今日はいい天気ですね", extra={"seed": 1})
    )
    assert resp.success is True, resp.error
    assert resp.audio_data

    with wave.open(io.BytesIO(resp.audio_data), "rb") as w:
        assert w.getframerate() == 48000
        assert w.getnchannels() == 1
        frames = w.getnframes()
        raw = w.readframes(frames)

    duration = frames / 48000
    # 短文1文として妥当な長さ（T2 実測 3.40 秒）
    assert 1.0 < duration < 15.0
    assert resp.duration_sec is not None
    assert abs(resp.duration_sec - duration) < 0.5

    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    peak = max(abs(s) for s in samples) / 32768
    # 無音でない（T2 実測 peak 0.81）
    assert peak > 0.05
