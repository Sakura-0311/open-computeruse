"""Local offline Whisper speech-to-text for the floating bar.

All heavy libraries (faster_whisper, numpy) are imported lazily inside functions
so cold-start and non-voice workflows pay zero import cost.
"""

from __future__ import annotations

import base64
from io import BytesIO
import json
import re
import os
from pathlib import Path
import threading
import time
import wave

from .state_migration import get_cached_state_dir

MODEL_CHOICES = ("tiny", "base", "small")
MODEL_EXPECTED_BYTES = {
    "tiny": 75 * 1024 * 1024,
    "base": 145 * 1024 * 1024,
    "small": 484 * 1024 * 1024,
}
MAX_WAV_BYTES = 15 * 1024 * 1024
TARGET_SAMPLE_RATE = 16000

_LOCALE_TO_WHISPER_LANG = {
    "zh": "zh",
    "en": "en",
    "ja": "ja",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "it": "it",
    "ru": "ru",
    "es": "es",
}


def whisper_language_from_locale(locale: str | None) -> str | None:
    """Map a UI locale tag (e.g. 'zh-TW', 'de-DE', 'en-US') to a Whisper ISO 639-1 code.

    Returns None for empty/unrecognized tags so Whisper auto-detects instead of forcing Chinese.
    """
    if not isinstance(locale, str):
        return None
    primary = locale.strip().replace("_", "-").split("-", 1)[0].lower()
    return _LOCALE_TO_WHISPER_LANG.get(primary)


def default_model_dir() -> Path:
    """Return the local Whisper model directory, respecting OPEN_COMPUTERUSE_STATE_DIR."""
    override = os.environ.get("OPEN_COMPUTERUSE_STATE_DIR")
    base = Path(override) if override else get_cached_state_dir().active_dir
    return base / "whisper-models"


def _validate_model(model: str | None) -> str:
    value = (model or "tiny").strip().lower()
    if value not in MODEL_CHOICES:
        raise ValueError(f"Unsupported local Whisper model: {value}")
    return value


def _read_model_json(path: Path):
    # Official tiny/base/small sidecars are small; cap local reads and reject
    # empty/truncated JSON (including incomplete cache downloads).
    if not path.is_file() or not 0 < path.stat().st_size <= 16 * 1024 * 1024:
        raise ValueError("Incomplete model metadata")
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _complete_model_directory(path: Path, *, minimum_weight_bytes: int = 1_000_000) -> bool:
    """Require all offline CTranslate2/Whisper assets in one directory.

    faster-whisper 1.2.1 loads a missing tokenizer via from_pretrained even
    with local_files_only=True. preprocessor_config.json is optional for the
    supported Systran tiny/base/small models; the feature extractor defaults apply.
    This is an asset-readiness check, not a cryptographic weight-integrity test.
    """
    try:
        weights = path / "model.bin"
        if not weights.is_file() or weights.stat().st_size < minimum_weight_bytes:
            return False
        config = _read_model_json(path / "config.json")
        if not isinstance(config, dict) or not all(isinstance(config.get(key), list) for key in ("lang_ids", "suppress_ids", "suppress_ids_begin")):
            return False
        tokenizer = _read_model_json(path / "tokenizer.json")
        if not isinstance(tokenizer, dict) or not isinstance(tokenizer.get("model"), dict) or not tokenizer["model"]:
            return False
        # Official converted models use vocabulary.txt; newer compatible
        # CTranslate2 conversions may use vocabulary.json instead.
        vocabulary = path / "vocabulary.txt"
        if not vocabulary.is_file() or vocabulary.stat().st_size <= 0:
            tokens = _read_model_json(path / "vocabulary.json")
            if not isinstance(tokens, (dict, list)) or not tokens:
                return False
        preprocessor = path / "preprocessor_config.json"
        if preprocessor.exists() or preprocessor.is_symlink():
            if not isinstance(_read_model_json(preprocessor), dict):
                return False
        return True
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return False


def _official_weight_floor(model: str) -> int:
    # The three Systran snapshots are distributed as float16 weights of about
    # 75.5 / 145 / 484 decimal MB. Leave margin for version/MB-vs-MiB differences
    # while rejecting visibly truncated official cache files. Direct converted
    # folders retain their lower existing floor for quantized local models.
    return int(MODEL_EXPECTED_BYTES[model] * 0.9)


def _find_model_path(model_dir: Path, model: str) -> Path | None:
    # Direct local conversion first. Never mix sidecars across snapshots.
    direct = model_dir / model
    if _complete_model_directory(direct):
        return direct
    hf_dir = model_dir / f"models--Systran--faster-whisper-{model}"
    snapshots = hf_dir / "snapshots"
    minimum = _official_weight_floor(model)
    try:
        # Prefer the current Hugging Face revision, then other complete cached
        # revisions. A partial current snapshot must not be passed by model name.
        ref = hf_dir / "refs" / "main"
        if ref.is_file() and ref.stat().st_size <= 128:
            revision = ref.read_text(encoding="ascii").strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}", revision):
                current = snapshots / revision
                if _complete_model_directory(current, minimum_weight_bytes=minimum):
                    return current
    except (OSError, ValueError, UnicodeError):
        pass
    try:
        for candidate in sorted(snapshots.iterdir(), reverse=True):
            if candidate.is_dir() and _complete_model_directory(candidate, minimum_weight_bytes=minimum):
                return candidate
    except (OSError, ValueError, UnicodeError):
        pass
    return None


def _model_snapshot_exists(model_dir: Path, model: str) -> bool:
    """Check for one usable local model's assets without network access."""
    return _find_model_path(model_dir, model) is not None


def wav_bytes_to_float32_16k(wav_bytes: bytes):
    """Decode PCM 16-bit WAV bytes into a mono 16 kHz float32 numpy array without ffmpeg."""
    if not isinstance(wav_bytes, (bytes, bytearray)) or len(wav_bytes) < 44:
        raise ValueError("Invalid or empty WAV audio")
    if len(wav_bytes) > MAX_WAV_BYTES:
        raise ValueError("Audio clip exceeds maximum allowed size")
    import numpy as np

    try:
        with wave.open(BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            frames = wf.getnframes()
            if channels < 1 or channels > 2 or sampwidth != 2 or framerate < 4000 or framerate > 96000:
                raise ValueError("WAV must be 16-bit PCM mono or stereo")
            if frames <= 0:
                raise ValueError("WAV contains no audio frames")
            raw = wf.readframes(frames)
    except wave.Error as exc:
        raise ValueError("Invalid WAV header") from exc

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels == 2:
        samples = samples.reshape(-1, 2).mean(axis=1)
    if framerate != TARGET_SAMPLE_RATE:
        duration = len(samples) / float(framerate)
        target_len = max(1, int(round(duration * TARGET_SAMPLE_RATE)))
        old_idx = np.linspace(0.0, len(samples) - 1, num=len(samples), dtype=np.float32)
        new_idx = np.linspace(0.0, len(samples) - 1, num=target_len, dtype=np.float32)
        samples = np.interp(new_idx, old_idx, samples).astype(np.float32)
    return samples


def _dir_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


class LocalWhisperEngine:
    """Thread-safe lazy local faster-whisper wrapper (strictly offline at transcribe time)."""

    def __init__(self, model_dir: Path | None = None) -> None:
        self._model_dir_override = Path(model_dir) if model_dir is not None else None
        self._lock = threading.Lock()
        self._download_lock = threading.Lock()
        self._download_state: dict = {
            "downloading": False,
            "model": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0,
            "stage": "idle",
            "error": "",
        }
        self._loaded_model = None
        self._loaded_name: str | None = None
        self._loaded_dir: Path | None = None

    def _set_download_state(self, **updates) -> None:
        with self._download_lock:
            self._download_state.update(updates)

    def download_progress(self) -> dict:
        with self._download_lock:
            return dict(self._download_state)

    def model_dir(self) -> Path:
        return self._model_dir_override if self._model_dir_override is not None else default_model_dir()

    @staticmethod
    def _backend_installed() -> bool:
        try:
            import importlib.util
            return importlib.util.find_spec("faster_whisper") is not None
        except Exception:
            return False

    def status(self, model: str = "tiny") -> dict:
        try:
            model_name = _validate_model(model)
        except ValueError as exc:
            return {"ok": False, "error": "invalid_model", "message": str(exc)}
        directory = self.model_dir()
        return {
            "ok": True,
            "backend_installed": self._backend_installed(),
            "model": model_name,
            "model_choices": list(MODEL_CHOICES),
            "model_ready": _model_snapshot_exists(directory, model_name),
            "model_dir": str(directory),
            "download": self.download_progress(),
            "offline": True,
        }

    def download_model(self, model: str = "tiny") -> dict:
        """Explicitly download the selected Whisper model (called only on user action)."""
        try:
            model_name = _validate_model(model)
        except ValueError as exc:
            return {"ok": False, "error": "invalid_model", "message": str(exc)}
        if not self._backend_installed():
            return {"ok": False, "error": "backend_missing", "message": "faster-whisper is not installed"}
        directory = self.model_dir()
        directory.mkdir(parents=True, exist_ok=True)
        expected = MODEL_EXPECTED_BYTES.get(model_name, 75 * 1024 * 1024)
        hf_subdir = directory / f"models--Systran--faster-whisper-{model_name}"
        baseline = _dir_bytes(hf_subdir) + _dir_bytes(directory / model_name)
        self._set_download_state(
            downloading=True,
            model=model_name,
            downloaded_bytes=baseline,
            total_bytes=expected,
            percent=min(99, int(baseline * 100 / max(1, expected))) if baseline > 0 else 0,
            stage="downloading",
            error="",
        )
        stop_poll = threading.Event()

        def _poll_bytes() -> None:
            while not stop_poll.wait(0.35):
                current = _dir_bytes(hf_subdir) + _dir_bytes(directory / model_name)
                pct = min(99, int(current * 100 / max(1, expected)))
                self._set_download_state(downloaded_bytes=current, percent=pct)

        poller = threading.Thread(target=_poll_bytes, name="whisper-dl-progress", daemon=True)
        poller.start()
        try:
            from faster_whisper import WhisperModel
            from faster_whisper.utils import download_model
            start = time.monotonic()
            with self._lock:
                model_path = Path(download_model(model_name, cache_dir=str(directory), local_files_only=False))
                if (not _complete_model_directory(model_path, minimum_weight_bytes=_official_weight_floor(model_name))
                        or _find_model_path(directory, model_name) is None):
                    raise ValueError("Downloaded model is incomplete; retry the explicit download.")
                instance = WhisperModel(
                    str(model_path),
                    device="cpu",
                    compute_type="int8",
                    download_root=str(directory),
                    local_files_only=True,
                )
                self._loaded_model = instance
                self._loaded_name = model_name
                self._loaded_dir = model_path
            final_bytes = _dir_bytes(hf_subdir) + _dir_bytes(directory / model_name)
            self._set_download_state(
                downloading=False,
                model=model_name,
                downloaded_bytes=max(final_bytes, expected if final_bytes == 0 else final_bytes),
                total_bytes=max(expected, final_bytes),
                percent=100,
                stage="done",
                error="",
            )
            return {
                "ok": True,
                "model": model_name,
                "model_ready": True,
                "model_dir": str(directory),
                "download": self.download_progress(),
                "ms": round((time.monotonic() - start) * 1000),
            }
        except Exception as exc:
            err_msg = str(exc)[:240]
            self._set_download_state(
                downloading=False,
                model=model_name,
                stage="failed",
                error=err_msg,
            )
            return {
                "ok": False,
                "error": "download_failed",
                "message": err_msg,
                "download": self.download_progress(),
            }
        finally:
            stop_poll.set()
            poller.join(0.5)

    def _get_offline_model(self, model_name: str, directory: Path):
        model_path = _find_model_path(directory, model_name)
        if model_path is None:
            raise ValueError("Local model is incomplete; explicit download required.")
        if self._loaded_model is not None and self._loaded_name == model_name and self._loaded_dir == model_path:
            return self._loaded_model
        from faster_whisper import WhisperModel
        instance = WhisperModel(
            str(model_path),
            device="cpu",
            compute_type="int8",
            download_root=str(directory),
            local_files_only=True,
        )
        self._loaded_model = instance
        self._loaded_name = model_name
        self._loaded_dir = model_path
        return instance

    def transcribe(self, wav_bytes: bytes, model: str = "tiny", language: str | None = None) -> dict:
        """Transcribe WAV audio strictly offline using locally cached model files."""
        try:
            model_name = _validate_model(model)
        except ValueError as exc:
            return {"ok": False, "error": "invalid_model", "message": str(exc)}
        if not self._backend_installed():
            return {"ok": False, "error": "backend_missing", "message": "faster-whisper is not installed"}
        directory = self.model_dir()
        if not _model_snapshot_exists(directory, model_name):
            return {
                "ok": False,
                "error": "model_not_downloaded",
                "model": model_name,
                "model_dir": str(directory),
                "offline": True,
            }
        try:
            audio = wav_bytes_to_float32_16k(wav_bytes)
        except ValueError as exc:
            return {"ok": False, "error": "invalid_audio", "message": str(exc)}

        start = time.monotonic()
        lang = whisper_language_from_locale(language)
        try:
            with self._lock:
                engine = self._get_offline_model(model_name, directory)
                # Filter non-speech/noise before decoding so background hum or fan noise
                # cannot trigger multi-temperature Whisper retries lasting 50-90s on CPU.
                segments, info = engine.transcribe(
                    audio,
                    language=lang,
                    beam_size=1,
                    vad_filter=True,
                    condition_on_previous_text=False,
                )
                text = "".join(seg.text for seg in segments).strip()
            return {
                "ok": True,
                "text": text,
                "language": getattr(info, "language", lang),
                "model": model_name,
                "ms": round((time.monotonic() - start) * 1000),
                "offline": True,
            }
        except Exception as exc:
            return {"ok": False, "error": "transcribe_failed", "message": str(exc)[:240], "offline": True}


def decode_audio_request(body: dict) -> tuple[bytes, str, str | None]:
    """Parse JSON request body for /_hub/admin/voice-transcribe."""
    b64 = body.get("audio_b64")
    if not isinstance(b64, str) or not b64:
        raise ValueError("Missing audio_b64")
    raw = base64.b64decode(b64, validate=True)
    model = body.get("model") if isinstance(body.get("model"), str) else "tiny"
    raw_lang = body.get("language")
    language = whisper_language_from_locale(raw_lang) if isinstance(raw_lang, str) else None
    return raw, model, language
