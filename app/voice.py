"""Голосовые сообщения → текст (Whisper).

По умолчанию модель работает локально на нашем сервере (faster-whisper): голос клиента никуда не уходит,
это проще с DSGVO. Аудио не сохраняется, в переписку попадает только распознанный текст.
WHISPER_BACKEND: local (по умолчанию) | openai (нужен OPENAI_API_KEY) | off.
"""
import io
import logging
import threading

import httpx

from . import config

log = logging.getLogger("visumcenter.voice")

MAX_AUDIO_BYTES = 3 * 1024 * 1024  # ~3 минуты opus; длиннее голосовые в чат не принимаем
_model = None
_lock = threading.Lock()  # одна расшифровка за раз, чтобы не занимать все ядра общего сервера


def enabled() -> bool:
    if config.WHISPER_BACKEND == "openai":
        return bool(config.OPENAI_API_KEY)
    return config.WHISPER_BACKEND == "local"


def _local(audio: bytes) -> str:
    global _model
    from faster_whisper import WhisperModel  # тяжёлый импорт только при первом голосовом

    with _lock:
        if _model is None:
            _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8",
                                  cpu_threads=config.WHISPER_THREADS, download_root=str(config.DATA_DIR / "whisper"))
        segments, _info = _model.transcribe(io.BytesIO(audio), beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()


def _openai(audio: bytes, filename: str) -> str:
    r = httpx.post(
        "https://api.openai.com/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
        files={"file": (filename, audio)},
        data={"model": config.OPENAI_TRANSCRIBE_MODEL},
        timeout=60,
    )
    r.raise_for_status()
    return str(r.json().get("text", "")).strip()


def transcribe(audio: bytes, filename: str = "voice.ogg") -> str:
    """Текст голосового или пустая строка, если распознать не удалось."""
    if not audio or len(audio) > MAX_AUDIO_BYTES or not enabled():
        return ""
    try:
        text = _openai(audio, filename) if config.WHISPER_BACKEND == "openai" else _local(audio)
    except Exception as e:  # битый файл, нет сети при первой загрузке модели и т. п.
        log.error("Whisper: %s", e)
        return ""
    return text[:4000]
