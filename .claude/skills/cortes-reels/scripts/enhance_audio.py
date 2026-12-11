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

# Perfis (o usuário achou o primeiro tratamento "robótico": IA a 100% + compressor + loudnorm dinâmico).
# atten = quanto a IA pode tirar (dB); eq/comp = cadeia depois da IA. O volume final é ganho linear + limitador
# só nos picos (não o loudnorm dinâmico, que achata a voz).
PERFIS = {
    "natural": {"atten": "10", "eq": "highpass=f=80,equalizer=f=300:t=q:w=1:g=-2", "comp": ""},
    "equilibrado": {"atten": "15", "eq": "highpass=f=80,equalizer=f=300:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1:g=1",
                    "comp": "acompressor=threshold=-16dB:ratio=1.5:attack=20:release=250"},
    "limpo": {"atten": "20", "eq": "highpass=f=80,equalizer=f=300:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1:g=1",
              "comp": "acompressor=threshold=-16dB:ratio=1.5:attack=20:release=250"},
    "forte": {"atten": "none", "eq": "highpass=f=80,equalizer=f=300:t=q:w=1:g=-3,equalizer=f=3500:t=q:w=1:g=2",
              "comp": "acompressor=threshold=-22dB:ratio=3:attack=5:release=120:makeup=2"},
}
TARGET = -14.0  # LUFS (Instagram)
LIMIT = "alimiter=limit=0.75:attack=5:release=50:level=false"  # −2,5 dBFS: depois do AAC o pico real fica ≈ −1,5 dBTP


def loudness(path, af=""):
    """Loudness integrada (LUFS) do arquivo, depois do filtro af."""
    chain = (af + "," if af else "") + "ebur128=framelog=quiet"
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", chain, "-f", "null", "-"],
                       capture_output=True, text=True)
    import re
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])


NOISY_DB = -45.0  # piso de ruído (p10 do RMS em janelas de 0,5 s) acima disso → tratar o áudio


def noise_floor(wav):
    """Piso de ruído e mediana da fala (dBFS) de um WAV mono 16 bits."""
    import wave
    import numpy as np
    w = wave.open(str(wav))
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float) / 32768
    n = w.getframerate() // 2
    r = np.array([20 * np.log10(np.sqrt(np.mean(x[i:i + n] ** 2)) + 1e-9) for i in range(0, len(x) - n, n)])
    return float(np.percentile(r, 10)), float(np.percentile(r, 50))


def finish(src, dst, chain):
    """Aplica a cadeia, leva a −14 LUFS por ganho linear e limita só os picos."""
    gain = TARGET - loudness(src, chain)
    af = ",".join(x for x in [chain, f"volume={gain:.2f}dB", LIMIT, "aresample=48000"] if x)
    ff("-i", str(src), "-af", af, "-c:a", "pcm_s16le", str(dst))




def ff(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--denoise", help="pasta preparada por setup_denoise.sh")
    ap.add_argument("--check", action="store_true", help="só mede o ruído e diz se vale tratar")
    ap.add_argument("--perfil", choices=list(PERFIS), default="equilibrado")
    ap.add_argument("--atten", help="sobrescreve o limite de redução da IA em dB (none = total)")
    ap.add_argument("--video", dest="modo", choices=["1080", "copy", "none"], default="1080")
    ap.add_argument("--ab", help="início,fim em segundos de um trecho para comparar antes/depois")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.video).stem
    pf = PERFIS[a.perfil]
    atten = a.atten or pf["atten"]
    tag = f"{stem}_{a.perfil}"
    raw, den, fin = out / f"{stem}_orig.wav", out / f"{tag}_ia.wav", out / f"{tag}_audio_melhorado.wav"
    ff("-i", a.video, "-vn", "-ac", "1", "-ar", "48000", str(raw))
    floor, speech = noise_floor(raw)
    need = floor > NOISY_DB
    print(f"piso de ruído {floor:.1f} dBFS · fala {speech:.1f} dBFS · {'TRATAR' if need else 'ok, não precisa'}")
    if a.check:
        return
    if not a.denoise:
        sys.exit("--denoise é obrigatório para tratar")
    d = Path(a.denoise)
    subprocess.run([str(d / "venv/bin/python"), str(Path(__file__).parent / "df_denoise.py"), str(raw), str(den),
                    atten, str(d / "modelo/DeepFilterNet3")], check=True)
    finish(den, fin, ",".join(x for x in [pf["eq"], pf["comp"]] if x))
    print("ok", fin)
    if a.ab:
        s, e = a.ab.split(",")
        cut = out / f"{stem}_trecho_orig.wav"
        ff("-ss", s, "-to", e, "-i", str(raw), "-c:a", "pcm_s16le", str(cut))
        finish(cut, out / f"{stem}_antes.wav", "")   # original no mesmo volume, para comparar com justiça
        ff("-ss", s, "-to", e, "-i", str(fin), "-c:a", "pcm_s16le", str(out / f"{tag}_depois.wav"))
        print("ok antes/depois", s, e)
    if a.modo == "1080":
        dst = out / f"{tag}.mp4"
        ff("-stats", "-i", a.video, "-i", str(fin), "-map", "0:v:0", "-map", "1:a:0", "-vf", video_chain(probe(a.video), False),
           "-r", "30", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(dst))
        print("ok", dst)
    elif a.modo == "copy":
        dst = out / f"{tag}.mov"
        ff("-i", a.video, "-i", str(fin), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "256k", "-shortest", str(dst))
        print("ok", dst)


if __name__ == "__main__":
    main()
