"""Irodori-TTS v5 connector via speech.cpp (GGUF, local CPU inference).

Runs the speech.cpp binary as a subprocess:

    speech tts <model.gguf> -o - --voice none [--speed N] [options] <text>

and reads the 48kHz / 16bit / mono WAV from stdout. CPU synthesis is slow
(RTFx ~0.04 measured on the dev VM: ~90s for a short sentence), so the
default timeout is in minutes, not seconds.
"""

import asyncio
import io
import os
import shutil
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import ClassVar

from tts_plugin_bridge.protocol import TTSConnector, TTSRequest, TTSResponse

DEFAULT_MODEL_PATH = "models/Irodori-TTS-1.3B-v5-Q4_K.gguf"
DEFAULT_TIMEOUT_SEC = 900.0
# speech.cpp --speed range (bridge TTSRequest.speed is 0.1-3.0)
SPEED_MIN = 0.25
SPEED_MAX = 4.0


def _default_speech_bin() -> str:
    env = os.environ.get("SPEECH_CPP_BIN")
    if env:
        return env
    found = shutil.which("speech")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "speech"
    if local.exists():
        return str(local)
    return "speech"


def _is_path_like(model: str) -> bool:
    """A model given as a filesystem path vs a speech.cpp catalog name."""
    return "/" in model or model.endswith(".gguf")


class IrodoriConnector(TTSConnector):
    """Irodori-TTS v5 Small (speech.cpp GGUF) engine connector.

    Args:
        model_path: Path to the GGUF model file, or a speech.cpp catalog
            name (e.g. "irodori-tts-v5:q4_k"). Defaults to the
            IRODORI_MODEL environment variable, else
            "models/Irodori-TTS-1.3B-v5-Q4_K.gguf" relative to the CWD.
        speech_bin: Path to the speech.cpp binary. Defaults to the
            SPEECH_CPP_BIN environment variable, else "speech" on PATH,
            else ~/.local/bin/speech.
        timeout: Synthesis timeout in seconds (default 900; CPU synthesis
            takes roughly 25x the audio duration).

    Request parameters:
        speed: Passed to speech.cpp --speed, clamped to 0.25-4.0.
        pitch / volume: speech.cpp has no equivalent option, so they are
            ignored (documented behavior, not an error).
        extra["voice_caption"]: Voice description (--voice-caption).
        extra["instructions"]: Speaking-style description (--instructions).
        extra["seed"]: Random seed (--seed).
        extra["steps"]: RF steps (--steps, engine default 40).
        Tags inside the text (e.g. "[calm]...", "<whisper>...</whisper>")
        are passed through verbatim.
    """

    ENGINE_NAME = "irodori"
    SUPPORTED_PARAMS: ClassVar[list[str]] = ["speed", "voice_caption", "instructions", "seed", "steps"]
    SAMPLE_RATE = 48000

    def __init__(
        self,
        model_path: str | None = None,
        speech_bin: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SEC,
    ):
        self.model_path = (
            model_path or os.environ.get("IRODORI_MODEL") or DEFAULT_MODEL_PATH
        )
        self.speech_bin = speech_bin or _default_speech_bin()
        self.timeout = timeout

    # -- availability -----------------------------------------------------

    def _binary_ok(self) -> bool:
        p = Path(self.speech_bin)
        if "/" in self.speech_bin:
            return p.is_file() and os.access(p, os.X_OK)
        return shutil.which(self.speech_bin) is not None

    def _model_ok(self) -> bool:
        if not _is_path_like(self.model_path):
            return True  # catalog name: speech.cpp resolves/downloads it
        return Path(self.model_path).is_file()

    async def is_available(self) -> bool:
        """True when the speech.cpp binary and the model file are present."""
        return self._binary_ok() and self._model_ok()

    # -- synthesis --------------------------------------------------------

    def _build_argv(self, req: TTSRequest) -> list[str]:
        speed = min(max(req.speed, SPEED_MIN), SPEED_MAX)
        argv = [
            self.speech_bin,
            "tts",
            self.model_path,
            "-o",
            "-",
            "--voice",
            "none",
            "--speed",
            str(speed),
        ]
        extra = req.extra or {}
        if extra.get("voice_caption"):
            argv += ["--voice-caption", str(extra["voice_caption"])]
        if extra.get("instructions"):
            argv += ["--instructions", str(extra["instructions"])]
        if extra.get("seed") is not None:
            argv += ["--seed", str(extra["seed"])]
        if extra.get("steps") is not None:
            argv += ["--steps", str(extra["steps"])]
        argv.append(req.text)
        return argv

    async def synthesize(self, req: TTSRequest) -> TTSResponse:
        if not self._binary_ok():
            return TTSResponse.fail(
                f"speech.cpp binary not found or not executable: {self.speech_bin}"
            )
        if not self._model_ok():
            return TTSResponse.fail(f"model file not found: {self.model_path}")

        argv = self._build_argv(req)
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as e:
            return TTSResponse.fail(f"failed to run speech.cpp ({self.speech_bin}): {e}")

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return TTSResponse.fail(
                f"timeout: speech.cpp synthesis did not finish within "
                f"{self.timeout:g} seconds (タイムアウト)"
            )

        if proc.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()
            return TTSResponse.fail(
                f"speech.cpp exited with code {proc.returncode}: {detail}"
                if detail
                else f"speech.cpp exited with code {proc.returncode}"
            )

        try:
            audio_data, frames, rate = self._normalize_wav(stdout)
        except (wave.Error, EOFError) as e:
            return TTSResponse.fail(f"speech.cpp output is not a valid WAV: {e}")
        if frames == 0 or rate == 0:
            return TTSResponse.fail("speech.cpp output WAV is empty")

        return TTSResponse.ok(
            audio_data=audio_data,
            duration_sec=frames / rate,
            metadata={
                "engine": self.ENGINE_NAME,
                "sample_rate": rate,
                "model": self.model_path,
            },
        )

    @staticmethod
    def _normalize_wav(data: bytes) -> tuple[bytes, int, int]:
        """Rewrite the WAV with correct chunk sizes; return (bytes, frames, rate).

        speech.cpp writing to a pipe cannot seek back to finalize the WAV
        header, so RIFF/data sizes stay at placeholder values
        (0xFFFFFFFF / 0xFFFFFFFE) and header-derived frame counts are
        bogus. Rebuild the file from the actual sample bytes.
        """
        with wave.open(io.BytesIO(data), "rb") as w:
            channels = w.getnchannels()
            sampwidth = w.getsampwidth()
            rate = w.getframerate()
            raw = w.readframes(w.getnframes())
        frame_size = channels * sampwidth
        if frame_size:
            raw = raw[: len(raw) - (len(raw) % frame_size)]
        frames = len(raw) // frame_size if frame_size else 0
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth(sampwidth)
            w.setframerate(rate)
            w.writeframes(raw)
        return buf.getvalue(), frames, rate

    async def synthesize_stream(self, req: TTSRequest) -> AsyncIterator[bytes]:
        # speech.cpp produces the whole utterance at once; yield it as one
        # chunk (same shape as the kokoro connector). Nothing on failure.
        result = await self.synthesize(req)
        if result.success and result.audio_data:
            yield result.audio_data

    async def close(self) -> None:
        """No persistent resources to release (subprocess per request)."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
