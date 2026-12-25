"""Processo filho que reconhece o idioma falado. Entrada: um arquivo PCM por linha; saída: JSON por linha.

Fica separado do servidor para devolver a memória do modelo ao terminar.
"""
import json
import sys

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import get_speech_timestamps


def main():
    model = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2, download_root=sys.argv[1])
    for line in sys.stdin:
        audio = np.fromfile(line.strip(), np.float32)
        speech = sum(x["end"] - x["start"] for x in get_speech_timestamps(audio)) / 16000
        code, sure, _ = model.detect_language(audio) if speech >= 1 else ("", 0, None)
        print(json.dumps({"lang": code, "sure": float(sure), "speech": speech}), flush=True)


if __name__ == "__main__":
    main()
