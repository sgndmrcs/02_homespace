#!/usr/bin/env python3
"""Vinheta de abertura (opcional) para os cortes: renderiza a vinheta HyperFrames com o título de
cada corte e junta na frente do MP4 SEM recomprimir o corte (concat com -c copy).

Uso:
    python3 vinheta.py clips.json PASTA_DOS_CORTES [--only ID ...] [--data "10 de dezembro · Advento"]
                       [--rotulo HOMILIA] [--out PASTA]

Gera PASTA/ID_com_vinheta.mp4 (o MP4 original fica intacto). Sem telemetria da HyperFrames.
Requer Node 22.19+, FFmpeg e as skills hyperframes/hyperframes-cli em .claude/skills/.
"""
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
LAUNCHER = SKILLS / "hyperframes" / "scripts" / "plugin-cli.mjs"
PROJECT = Path(__file__).resolve().parents[1] / "vinheta"
ENV = {**os.environ, "DO_NOT_TRACK": "1", "HYPERFRAMES_NO_TELEMETRY": "1"}


def probe(path, entries):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips")
    ap.add_argument("folder")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--data", default="")
    ap.add_argument("--rotulo", default="HOMILIA")
    ap.add_argument("--out")
    a = ap.parse_args()
    folder = Path(a.folder)
    out_dir = Path(a.out) if a.out else folder
    out_dir.mkdir(parents=True, exist_ok=True)
    clips = json.loads(Path(a.clips).read_text())["clips"]
    for c in clips:
        if a.only and c["id"] not in a.only:
            continue
        src = folder / f"{c['id']}.mp4"
        if not src.exists():
            print(f"falta {src}")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            raw, mux = tmp / "vinheta.mp4", tmp / "vinheta_mux.mp4"
            variables = {"titulo": c.get("title", c["id"]), "data": a.data, "rotulo": a.rotulo}
            subprocess.run(["node", str(LAUNCHER), "render", "--quality", "delivery", "--fps", "30",
                            "--variables", json.dumps(variables, ensure_ascii=False), "--output", str(raw)],
                           cwd=PROJECT, env=ENV, check=True, stdout=subprocess.DEVNULL)
            # Mesmos parâmetros do corte (H.264 High, 30 fps, timescale e áudio AAC iguais) para o concat sem recompressão.
            v = probe(src, "stream=codec_type,time_base,sample_rate,channels")["streams"]
            vs = next(s for s in v if s["codec_type"] == "video")
            au = next(s for s in v if s["codec_type"] == "audio")
            layout = "mono" if au["channels"] == 1 else "stereo"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-f", "lavfi", "-i",
                            f"anullsrc=r={au['sample_rate']}:cl={layout}", "-shortest",
                            "-c:v", "libx264", "-profile:v", "high", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
                            "-video_track_timescale", vs["time_base"].split("/")[1],
                            "-c:a", "aac", "-b:a", "192k", str(mux)], check=True)
            lst = tmp / "lista.txt"
            lst.write_text(f"file '{mux}'\nfile '{src.resolve()}'\n")
            dst = out_dir / f"{c['id']}_com_vinheta.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-c", "copy", "-movflags", "+faststart", str(dst)], check=True)
        d = float(probe(dst, "format=duration")["format"]["duration"])
        print(f"ok {dst.name}  {d:.1f}s")


if __name__ == "__main__":
    main()
