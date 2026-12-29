"""Authenticated loopback streaming ASR. Audio is never persisted."""
import base64
import hashlib
import os
import re
import tarfile
import tempfile
import threading
import time
from pathlib import Path

from .voice_stt import default_model_dir

ASR = "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16"
KWS = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
WEIGHTS = {
    "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16/decoder-epoch-99-avg-1.int8.onnx": "4b618d383af304cfae281dbf0a53e8bf442c2f0502256cd5694bd6567ebdd834",
    "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16/encoder-epoch-99-avg-1.int8.onnx": "db6f51551762e40e549166fe041ea3e45464370b595e9ad23f06478ec3794fbb",
    "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16/joiner-epoch-99-avg-1.int8.onnx": "bdda356d6f9b8c2d7cee9ee0e26075fa537490f7fd06520be408d287073667b9",
    "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16/tokens.txt": "a8e0e4ec53810e433789b54a5c0134a7eaa2ffca595a6334d54c00da858841d3",
    "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20/encoder-epoch-13-avg-2-chunk-8-left-64.int8.onnx": "2ca84d6bfe73e1ea3c9c49f600f7cad1c9ddd423c53c906b8bfe802444dd78d5",
    "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20/joiner-epoch-13-avg-2-chunk-8-left-64.int8.onnx": "190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1",
    "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20/decoder-epoch-13-avg-2-chunk-8-left-64.onnx": "63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21",
    "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20/tokens.txt": "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0",
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"
}
ARCHIVES = {
    ASR: ("asr-models", "2b7c63322b32e5e0f2526043a1103366119ca58dd615cd7105a37c01db9553d7"),
    KWS: ("kws-models", "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6"),
    "silero_vad.onnx": ("asr-models", WEIGHTS["silero_vad.onnx"]),
}
STOP = """t íng @停
t íng zh ǐ @停止
t íng x ià @停下
zh ù sh ǒu @住手
k uài t íng @快停
b ié d òng @别动
q ǔ x iāo @取消
z àn t íng @暂停
S T AA1 P @stop
K AE1 N S AH0 L @cancel
"""
_download = threading.Lock()


def model_root():
    return default_model_dir().parent / "streaming-v1"


def verified(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == digest


def install():
    """Only an explicit local button may fetch pinned archives. Also accepts pre-staged files."""
    import httpx
    root = model_root()
    root.mkdir(parents=True, exist_ok=True)
    if not _download.acquire(blocking=False):
        return {"ok": False}
    try:
        with tempfile.TemporaryDirectory(dir=root) as scratch:
            for name, (release, digest) in ARCHIVES.items():
                files = [k for k in WEIGHTS if k.split("/")[0] == name]
                if all(verified(root / k, WEIGHTS[k]) for k in files):
                    continue
                leaf = name if name.endswith(".onnx") else name + ".tar.bz2"
                archive = root / "import" / leaf
                if not verified(archive, digest):
                    archive = Path(scratch) / leaf
                    url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/{release}/{leaf}"
                    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as reply, archive.open("wb") as output:
                        reply.raise_for_status()
                        for data in reply.iter_bytes(262144):
                            if output.tell() + len(data) > 500_000_000:
                                raise ValueError("model size")
                            output.write(data)
                if not verified(archive, digest):
                    raise ValueError("archive checksum")
                if name.endswith(".onnx"):
                    (root / name).write_bytes(archive.read_bytes())
                    continue
                with tarfile.open(archive, "r|bz2") as pack:
                    for item in pack:
                        if item.name not in files or not item.isfile() or item.size > 60_000_000:
                            continue
                        blob = pack.extractfile(item).read()
                        if hashlib.sha256(blob).hexdigest() != WEIGHTS[item.name]:
                            raise ValueError("model checksum")
                        dest = root / item.name
                        dest.parent.mkdir(exist_ok=True)
                        tmp = Path(scratch) / "weight"
                        tmp.write_bytes(blob)
                        os.replace(tmp, dest)
        return {"ok": all(verified(root / k, h) for k, h in WEIGHTS.items())}
    finally:
        _download.release()


class Engines:
    def __init__(self, root):
        import sherpa_onnx as so
        if not all(verified(root / k, digest) for k, digest in WEIGHTS.items()):
            raise ValueError("voice pack missing")

        def params(model):
            return {key: str(root / next(k for k in WEIGHTS if k.startswith(model + "/" + key)))
                    for key in ("tokens", "encoder", "decoder", "joiner")}

        words = root / "stop.txt"
        words.write_text(STOP, encoding="utf-8")
        self.kws = so.KeywordSpotter(**params(KWS), keywords_file=str(words), num_threads=1,
                                     num_trailing_blanks=0, keywords_threshold=0.25)
        self.asr = so.OnlineRecognizer.from_transducer(**params(ASR), num_threads=2)
        self.config = so.VadModelConfig()
        self.config.silero_vad.model = str(root / "silero_vad.onnx")
        self.config.silero_vad.min_silence_duration = 0.36
        self.config.silero_vad.min_speech_duration = 0.08
        self.config.silero_vad.window_size = 512
        self.config.sample_rate = 16000


class Stream:
    def __init__(self, engines, dictate):
        import sherpa_onnx as so
        self.engines = engines
        self.spot = engines.kws.create_stream()
        self.audio = engines.asr.create_stream() if dictate else None
        self.vad = so.VoiceActivityDetector(engines.config, buffer_size_in_seconds=10) if dictate else None
        self.last = time.monotonic()
        self.seq = 0
        self.done = ""
        self.stopped = False
        self.lock = threading.Lock()

    def feed(self, pcm, final=False):
        import numpy as np
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if final:
            samples = np.concatenate((samples, np.zeros(9600, dtype=np.float32)))
        kws = self.engines.kws
        self.spot.accept_waveform(16000, samples)
        while kws.is_ready(self.spot):
            kws.decode_stream(self.spot)
            if kws.get_result(self.spot):
                self.stopped = True
                return {"ok": True, "stop": True}
        if self.audio is None:
            return {"ok": True}
        asr = self.engines.asr
        self.audio.accept_waveform(16000, samples)
        self.vad.accept_waveform(samples)
        boundary = not self.vad.empty()
        if final or boundary:
            self.audio.input_finished()
        while asr.is_ready(self.audio):
            asr.decode_stream(self.audio)
        piece = asr.get_result(self.audio).strip()
        text = self.done + piece
        if piece.lower() in {"停", "停止", "停下", "快停", "住手", "别动", "stop", "cancel"}:
            self.stopped = True
            return {"ok": True, "stop": True}
        if boundary:
            self.done = text
            self.audio = asr.create_stream()
            while not self.vad.empty():
                self.vad.pop()
        return {"ok": True, "text": text, "boundary": boundary}


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.engines = None
        self.streams = {}

    def close(self, key):
        with self.lock:
            self.streams.pop(key, None)

    def handle(self, command):
        op, key = command.get("op"), command.get("key")
        if op == "install":
            return install()
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            return {"ok": False}
        with self.lock:
            now = time.monotonic()
            self.streams = {k: v for k, v in self.streams.items() if now - v.last < 6}
            if op == "open" and len(self.streams) < 4 and key not in self.streams:
                if self.engines is None:
                    self.engines = Engines(model_root())
                self.streams[key] = Stream(self.engines, command.get("dictate") is True)
                return {"ok": True}
            if op == "close":
                self.streams.pop(key, None)
                return {"ok": True}
            stream = self.streams.get(key)
        if not stream or op not in ("frame", "end"):
            return {"ok": False}
        with stream.lock:
            if command.get("seq") != stream.seq or stream.stopped:
                return {"ok": False}
            stream.seq += 1
            stream.last = time.monotonic()
            audio = base64.b64decode(command["pcm"], validate=True)
            if len(audio) > 2560 or len(audio) % 2:
                raise ValueError("bad frame")
            result = stream.feed(audio, op == "end")
            if stream.stopped or op == "end":
                self.close(key)
            return result
