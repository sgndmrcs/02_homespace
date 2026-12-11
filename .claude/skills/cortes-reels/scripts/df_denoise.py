#!/usr/bin/env python3
"""Roda o DeepFilterNet3 num WAV mono 48 kHz, em blocos (áudio longo estoura a memória de uma vez só).

Uso: python df_denoise.py entrada.wav saida.wav [atten_lim_db|none] [pasta_do_modelo]
Precisa rodar com o python do venv criado por setup_denoise.sh.
Blocos de 60 s com 2 s de sobreposição e transição linear entre eles (sem emenda audível).
"""
import sys
import wave

import numpy as np
import torch
from df.enhance import enhance, init_df

BLOCK, OVER = 60, 2  # segundos

src, dst = sys.argv[1], sys.argv[2]
lim = float(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] != "none" else None
model, state, _ = init_df(sys.argv[4] if len(sys.argv) > 4 else None, log_level="ERROR")
w = wave.open(src)
sr = w.getframerate()
assert sr == state.sr(), sr
x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
n, b, o = len(x), BLOCK * sr, OVER * sr
y = np.zeros(n, np.float32)
start = 0
with torch.no_grad():
    while start < n:
        a, e = max(0, start - o), min(n, start + b)
        seg = enhance(model, state, torch.from_numpy(x[a:e].copy())[None], atten_lim_db=lim)[0].numpy()[: e - a]
        if a < start:  # transição linear na sobreposição com o bloco anterior
            k = start - a
            ramp = np.linspace(0, 1, k, dtype=np.float32)
            y[a:start] = y[a:start] * (1 - ramp) + seg[:k] * ramp
            y[start:e] = seg[k:]
        else:
            y[a:e] = seg
        start = e
o_ = wave.open(dst, "wb")
o_.setnchannels(1); o_.setsampwidth(2); o_.setframerate(sr)
o_.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
o_.close()
print("ok", dst, n / sr)
