#!/usr/bin/env python3
"""Monta a página de entrega (Artifact) dos cortes, com os MP4 originais byte a byte.

Uso:
    python3 delivery_page.py clips.json PASTA_DOS_CORTES --out PAGINA [--subtitle "Homilia ... · 6 Reels em 1080×1920."]

Os MP4 aprovados NÃO são recomprimidos. Como um Artifact aceita no máximo 15 MB por arquivo,
cada MP4 é guardado em pedaços de 12 MiB só para o transporte; a página junta os pedaços no
aparelho de quem abre, confere o SHA-256 contra o original e entrega UM arquivo MP4 inteiro
(botão "Baixar MP4", capability `downloads`).

Gera em PAGINA/: cortes-aprovados.html, meta.json, capas/*.jpg, partes/*.bin
Depois publique com a ferramenta Artifact (ver SKILL.md, seção Entregar).
"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

PART = 12 * 1024 * 1024
TEMPLATE = Path(__file__).resolve().parent.parent / "entrega" / "pagina.html"


def duration(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True, check=True)
    return round(float(r.stdout), 1)


def read_legenda(path):
    hook, caption = "", ""
    if path.exists():
        txt = path.read_text().strip()
        first, _, rest = txt.partition("\n")
        if first.lower().startswith("gancho"):
            hook = first.split(":", 1)[1].strip()
            caption = rest.strip()
        else:
            caption = txt
    return hook, caption


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips")
    ap.add_argument("folder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--only", help="ids separados por vírgula (uma página tem no máximo 256 MB)")
    args = ap.parse_args()
    cfg = json.loads(Path(args.clips).read_text())
    folder, out = Path(args.folder), Path(args.out)
    (out / "partes").mkdir(parents=True, exist_ok=True)
    (out / "capas").mkdir(parents=True, exist_ok=True)
    meta = []
    only = set(args.only.split(",")) if args.only else None
    for c in cfg["clips"]:
        if only and c["id"] not in only:
            continue
        video = folder / f"{c['id']}.mp4"
        data = video.read_bytes()
        parts = []
        for i in range(0, len(data), PART):
            rel = f"partes/{c['id']}.{i // PART:02d}.bin"
            (out / rel).write_bytes(data[i:i + PART])
            parts.append(rel)
        cover = f"capas/{c['id']}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "3", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "3", str(out / cover)], check=True)
        hook, caption = read_legenda(folder / f"{c['id']}_legenda.txt")
        meta.append({"file": video.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                     "dur": duration(video), "parts": parts, "cover": cover,
                     "title": c.get("title") or c["id"].split("-", 1)[-1].replace("-", " ").capitalize(),
                     "hook": hook or c.get("hook", ""), "caption": caption or c.get("caption", "")})
        print("ok", video.name, len(parts), "partes")
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    sub = args.subtitle or f"{len(meta)} Reels em 1080×1920."
    (out / "cortes-aprovados.html").write_text(TEMPLATE.read_text().replace("__SUBTITULO__", sub))
    total = sum(m["size"] for m in meta)
    print(f"total {total / 1e6:.0f} MB; publique em lotes de até 64 MB (limite por publicação)")
    if total > 250 * 1024 * 1024:
        print("ATENÇÃO: passa de 256 MB, o limite de uma página. Divida com --only em mais de uma página.")


if __name__ == "__main__":
    main()
