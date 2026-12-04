#!/usr/bin/env python3
"""Roda o DeepFilterNet3 num WAV mono 48 kHz. Uso: python df_denoise.py entrada.wav saida.wav [atten_lim_db|none] [pasta_do_modelo]
Precisa rodar com o python do venv criado por setup_denoise.sh."""
import sys, wave, numpy as np, torch
from df.enhance import enhance, init_df
src, dst, lim = sys.argv[1], sys.argv[2], (float(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] != "none" else None)
model, state, _ = init_df(sys.argv[4] if len(sys.argv) > 4 else None, log_level="ERROR")
w = wave.open(src); sr = w.getframerate(); assert sr == state.sr(), sr
x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
y = enhance(model, state, torch.from_numpy(x)[None], atten_lim_db=lim)[0].numpy()
o = wave.open(dst, "wb"); o.setnchannels(1); o.setsampwidth(2); o.setframerate(sr)
o.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes()); o.close()
print("ok", dst, len(y) / sr)
