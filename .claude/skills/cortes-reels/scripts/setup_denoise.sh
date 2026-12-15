#!/usr/bin/env bash
# Prepara a limpeza de voz por IA (DeepFilterNet3) num venv isolado. Uso: bash setup_denoise.sh PASTA
# PASTA recebe: venv/ (torch CPU + deepfilternet) e modelo/DeepFilterNet3/ (pesos do Hugging Face).
# O download padrão do DeepFilterNet (github.com/Rikorose) é bloqueado neste ambiente; por isso os pesos vêm do espelho fal/DeepFilterNet3.
set -euo pipefail
D="${1:?pasta}"; mkdir -p "$D"
if ! "$D/venv/bin/python" -c "import df.enhance" 2>/dev/null; then
  [ -x "$D/venv/bin/python" ] || python3 -m venv "$D/venv"
  "$D/venv/bin/pip" install -q torch torchaudio --index-url https://download.pytorch.org/whl/cpu
  "$D/venv/bin/pip" install -q numpy deepfilternet safetensors
  # torchaudio novo não tem mais torchaudio.backend; o df só usa isso como tipo
  IO=$("$D/venv/bin/python" -c "import importlib.util as u;print(u.find_spec('df').submodule_search_locations[0])")/io.py
  "$D/venv/bin/python" - "$IO" <<'PY'
import sys;p=sys.argv[1];t=open(p).read()
old="from torchaudio.backend.common import AudioMetaData"
if old in t and "AudioMetaData = object" not in t:
    t=t.replace(old,"try:\n    "+old+"\nexcept ImportError:\n    AudioMetaData = object")
open(p,'w').write(t)
PY
fi
M="$D/modelo/DeepFilterNet3"
if [ ! -f "$M/checkpoints/model_120.ckpt.best" ]; then
  mkdir -p "$M/checkpoints"
  curl -sSL -o "$M/config.ini" https://huggingface.co/fal/DeepFilterNet3/resolve/main/config.ini
  curl -sSL -o "$M/model.safetensors" https://huggingface.co/fal/DeepFilterNet3/resolve/main/model.safetensors
  "$D/venv/bin/python" -c "import torch,sys;from safetensors.torch import load_file;torch.save(load_file(sys.argv[1]),sys.argv[2])" \
    "$M/model.safetensors" "$M/checkpoints/model_120.ckpt.best"
fi
echo "ok: $D/venv/bin/python  modelo: $M"
