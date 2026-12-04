#!/usr/bin/env python3
"""Melhora o áudio de fala de um vídeo (celular gravando o som da igreja: ruído, eco, grave embolado).

Uso:
    bash setup_denoise.sh /scratch/denoise          # uma vez por sessão
    python3 enhance_audio.py VIDEO --out PASTA --denoise /scratch/denoise [--video 1080|copy|none] [--ab 20,40]

Cadeia: DeepFilterNet3 (IA: tira ruído de fundo e parte do eco, mantendo a voz) →
passa-alta 80 Hz → −3 dB em 300 Hz (tira o "embolado") → +2 dB em 3,5 kHz (clareza) →
compressor suave → loudnorm −14 LUFS / −1 dBTP (padrão Instagram).

Saídas em PASTA: <nome>_audio_melhorado.wav, <nome>_melhorado.mp4 (1080x1920, como os Reels) ou .mov (vídeo original
copiado sem recompressão), e com --ab trechos antes/depois (.wav) no MESMO volume para comparar com justiça.
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_clips import probe, video_chain, W, H  # noqa: E402

POST = ("highpass=f=80,equalizer=f=300:t=q:w=1:g=-3,equalizer=f=3500:t=q:w=1:g=2,"
        "acompressor=threshold=-22dB:ratio=3:attack=5:release=120:makeup=2,"
        "loudnorm=I=-14:TP=-1:LRA=9,aresample=48000")
NORM = "loudnorm=I=-14:TP=-1:LRA=9,aresample=48000"


def ff(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--denoise", required=True, help="pasta preparada por setup_denoise.sh")
    ap.add_argument("--atten", default="none", help="limite de redução do ruído em dB (none = total)")
    ap.add_argument("--video", dest="modo", choices=["1080", "copy", "none"], default="1080")
    ap.add_argument("--ab", help="início,fim em segundos de um trecho para comparar antes/depois")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.video).stem
    raw, den, fin = out / f"{stem}_orig.wav", out / f"{stem}_ia.wav", out / f"{stem}_audio_melhorado.wav"
    ff("-i", a.video, "-vn", "-ac", "1", "-ar", "48000", str(raw))
    d = Path(a.denoise)
    subprocess.run([str(d / "venv/bin/python"), str(Path(__file__).parent / "df_denoise.py"), str(raw), str(den),
                    a.atten, str(d / "modelo/DeepFilterNet3")], check=True)
    ff("-i", str(den), "-af", POST, "-c:a", "pcm_s16le", str(fin))
    print("ok", fin)
    if a.ab:
        s, e = a.ab.split(",")
        ff("-ss", s, "-to", e, "-i", str(raw), "-af", NORM, "-c:a", "pcm_s16le", str(out / f"{stem}_antes.wav"))
        ff("-ss", s, "-to", e, "-i", str(fin), "-c:a", "pcm_s16le", str(out / f"{stem}_depois.wav"))
        print("ok antes/depois", s, e)
    if a.modo == "1080":
        dst = out / f"{stem}_melhorado.mp4"
        ff("-stats", "-i", a.video, "-i", str(fin), "-map", "0:v:0", "-map", "1:a:0", "-vf", video_chain(probe(a.video), False),
           "-r", "30", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(dst))
        print("ok", dst)
    elif a.modo == "copy":
        dst = out / f"{stem}_melhorado.mov"
        ff("-i", a.video, "-i", str(fin), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "256k", "-shortest", str(dst))
        print("ok", dst)


if __name__ == "__main__":
    main()
