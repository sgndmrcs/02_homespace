#!/usr/bin/env python3
"""Transcreve um vídeo com timestamps por palavra (faster-whisper).

Uso:
    python3 transcribe.py VIDEO --out PASTA [--model medium] [--lang pt] [--vocab "Padre Fulano, Paróquia X"]

--vocab: nomes deste vídeo (padre, paróquia, comunidade). Vão ao Whisper como hotwords, que valem o vídeo
inteiro (o --prompt só pesa no começo). Use poucos nomes: testado com a lista bíblica inteira (31 termos),
o Whisper trocou pontos por vírgulas e errou palavras ("dificultades"); só com "Padre Marcos", o texto
ficou idêntico. A lista bíblica (vocabulario.txt) serve só para o make_clips conferir a grafia.

Gera em PASTA:
    audio.wav          áudio 16 kHz mono extraído do vídeo
    transcript.json    segmentos + palavras com início/fim (segundos)
    transcript.txt     texto legível com [mm:ss] por segmento
    transcript.srt     legenda do vídeo inteiro
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def fmt_ts(t: float, srt: bool = False) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    if srt:
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"
    return f"{int(h):02d}:{int(m):02d}:{s:05.2f}" if h else f"{int(m):02d}:{s:05.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="medium")
    ap.add_argument("--lang", default="pt")
    ap.add_argument("--prompt", default="Homilia católica, em português do Brasil.",
                    help="contexto inicial (pesa só no começo)")
    ap.add_argument("--vocab", default="", help="nomes deste vídeo, separados por vírgula (padre, paróquia...)")
    args = ap.parse_args()
    extra = [t.strip() for t in args.vocab.split(",") if t.strip()]
    hotwords = " ".join(extra) or None
    prompt = args.prompt + (f" {', '.join(extra)}." if extra else "")
    if hotwords:
        print(f"nomes deste vídeo: {', '.join(extra)}", file=sys.stderr)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    wav = out / "audio.wav"
    if not wav.exists():
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", args.video, "-vn", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", str(wav)], check=True)

    import wave
    import numpy as np
    from faster_whisper import WhisperModel
    # lê o WAV direto (evita depender da versão do PyAV usada pelo faster-whisper)
    with wave.open(str(wav)) as wf:
        audio = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768.0
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    t0 = time.time()
    segments, info = model.transcribe(
        audio, language=args.lang, word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500}, initial_prompt=prompt, hotwords=hotwords,
        beam_size=5, condition_on_previous_text=True,
    )

    data = {"language": info.language, "duration": info.duration, "segments": []}
    for seg in segments:
        words = [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip()}
                 for w in (seg.words or []) if w.word.strip()]
        data["segments"].append({"start": round(seg.start, 3), "end": round(seg.end, 3),
                                 "text": seg.text.strip(), "words": words})
        print(f"[{fmt_ts(seg.start)}] {seg.text.strip()}", flush=True)

    (out / "transcript.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    with open(out / "transcript.txt", "w") as f:
        for s in data["segments"]:
            f.write(f"[{fmt_ts(s['start'])} → {fmt_ts(s['end'])}] {s['text']}\n")
    with open(out / "transcript.srt", "w") as f:
        for i, s in enumerate(data["segments"], 1):
            f.write(f"{i}\n{fmt_ts(s['start'], True)} --> {fmt_ts(s['end'], True)}\n{s['text']}\n\n")
    print(f"\nOK: {len(data['segments'])} segmentos em {time.time() - t0:.0f}s → {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
