"""
Sesli test modu icin mikrofon (Groq Whisper) ve hoparlor (Edge-TTS) katmani.

Bas-konus mantigi: Enter ile kayit baslar, tekrar Enter ile biter. Sabit sureli kayit yok,
boylece musteri uzun konustugunda cumlesi kesilmez.
"""
import asyncio
import io
import re
import threading
from datetime import date
from typing import List

import edge_tts
import numpy as np
import sounddevice as sd
import soundfile as sf
from groq import Groq

MIN_RECORDING_SEC = 0.4
SILENCE_THRESHOLD = 0.01

MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
          "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

EMOJI_PATTERN = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF️‍⬀-⯿]"
)


def clean_for_speech(text: str) -> str:
    """LLM yanitini TTS'e uygun hale getirir: emoji/markdown temizler, ISO tarihleri okunur yapar."""
    def spoken_date(match: re.Match) -> str:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if not 1 <= month <= 12:
            return match.group(0)
        suffix = "" if year == date.today().year else f" {year}"
        return f"{day} {MONTHS[month - 1]}{suffix}"

    text = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", spoken_date, text)
    text = re.sub(rf"\b(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\s+({'|'.join(MONTHS)})", r"\1 ile \2 \3", text)  # 20-23 Eylül
    text = re.sub(rf"({'|'.join(MONTHS)})(\s+\d{{4}})?\s+[-–]\s+(\d)", r"\1\2 ile \3", text)          # 25 Eylül - 29 Eylül
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)   # [link](url) -> link
    text = EMOJI_PATTERN.sub("", text)
    text = re.sub(r"[*_#`>]", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\bTRY\b", "lira", text)
    return re.sub(r"\s+", " ", text).strip()


class VoiceIO:
    def __init__(self, groq_api_key: str, tts_voice: str, input_device=None):
        self.client = Groq(api_key=groq_api_key)
        self.tts_voice = tts_voice
        self.input_device = input_device
        device_info = sd.query_devices(input_device, "input")
        self.samplerate = int(device_info["default_samplerate"])
        print(f"🎤 Mikrofon: {device_info['name']} ({self.samplerate} Hz) | 🔊 Ses: {tts_voice}")

    def record_until_enter(self) -> np.ndarray:
        """Cagrildiginda kayda baslar, kullanici Enter'a basinca durur."""
        chunks: List[np.ndarray] = []
        lock = threading.Lock()

        def callback(indata, frames, time_info, status):
            with lock:
                chunks.append(indata.copy())

        with sd.InputStream(samplerate=self.samplerate, channels=1, dtype="float32",
                            device=self.input_device, callback=callback):
            input("🔴 Kaydediliyor... bitirmek için Enter ")

        with lock:
            return np.concatenate(chunks) if chunks else np.zeros((0, 1), dtype="float32")

    def transcribe(self, audio: np.ndarray) -> str:
        """Kaydi Groq Whisper ile metne cevirir. Sessiz/cok kisa kayitta bos dondurur."""
        duration = len(audio) / self.samplerate
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if duration < MIN_RECORDING_SEC or peak < SILENCE_THRESHOLD:
            print(f"⚠️ Ses algılanamadı (süre {duration:.1f} sn, seviye {peak:.3f})")
            return ""

        buffer = io.BytesIO()
        sf.write(buffer, audio, self.samplerate, format="WAV")
        transcription = self.client.audio.transcriptions.create(
            file=("kayit.wav", buffer.getvalue()),
            model="whisper-large-v3-turbo",
            language="tr",
            response_format="text",
        )
        return str(transcription).strip()

    def speak(self, text: str) -> None:
        spoken = clean_for_speech(text)
        if not spoken:
            return
        audio, samplerate = asyncio.run(self._synthesize(spoken))
        sd.play(audio, samplerate)
        sd.wait()

    async def _synthesize(self, text: str):
        mp3 = io.BytesIO()
        async for chunk in edge_tts.Communicate(text, self.tts_voice).stream():
            if chunk["type"] == "audio":
                mp3.write(chunk["data"])
        mp3.seek(0)
        return sf.read(mp3)
