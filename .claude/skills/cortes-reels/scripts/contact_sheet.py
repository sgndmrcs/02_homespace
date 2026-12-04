#!/usr/bin/env python3
"""Gera folhas de avaliação (prints) dos cortes: uma grade por vídeo com quadros no meio das legendas.

Uso:
    python3 contact_sheet.py PASTA_DOS_CORTES [--out PASTA] [--frames 8] [--cols 4] [--width 360]

Para cada X.mp4 com X.ass ao lado, gera PASTA/avaliacao/X.jpg; e uma visão geral avaliacao/00-geral.jpg
com o primeiro quadro de legenda de cada corte.
"""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent.parent / "fonts" / "Gelasio-Bold.ttf"


def ass_cards(ass_path):
    out = []
    for line in Path(ass_path).read_text().splitlines():
        if line.startswith("Dialogue: 0,"):
            _, st, en = line.split(",")[:3]
            out.append((to_s(st), to_s(en)))
    return sorted(set(out))  # cada linha do cartão é um evento: conta cartões, não linhas


def to_s(ts):
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def duration(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout)


def grab(video, t, width, dst):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={width}:-2", str(dst)], check=True)
    return Image.open(dst).convert("RGB")


def label(img, text, font):
    d = ImageDraw.Draw(img)
    pad = 6
    box = d.textbbox((0, 0), text, font=font)
    d.rectangle([0, 0, box[2] + 2 * pad, box[3] + 2 * pad], fill=(0, 0, 0))
    d.text((pad, pad), text, font=font, fill=(248, 228, 188))
    return img


def sheet(video, n, cols, width, out_path, tmp):
    ass = video.with_suffix(".ass")
    dur = duration(video)
    cards = ass_cards(ass) if ass.exists() else []
    if cards:
        pick = [cards[round(i * (len(cards) - 1) / max(1, n - 1))] for i in range(min(n, len(cards)))]
        times = sorted({round((a + min(b, dur - 0.05)) / 2, 2) for a, b in pick})
    else:
        times = [dur * (i + 0.5) / n for i in range(n)]
    font = ImageFont.truetype(str(FONT), max(14, width // 18))
    tiles = [label(grab(video, t, width, Path(tmp) / f"f{i}.png"), f"{int(t // 60)}:{t % 60:04.1f}", font)
             for i, t in enumerate(times)]
    w, h = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    head = max(40, width // 7)
    canvas = Image.new("RGB", (cols * w + (cols + 1) * 8, rows * h + (rows + 1) * 8 + head), (24, 24, 24))
    title_font = ImageFont.truetype(str(FONT), head // 2)
    ImageDraw.Draw(canvas).text((12, head // 4), f"{video.stem}  ·  {dur:.1f}s  ·  {len(cards)} legendas",
                                font=title_font, fill=(248, 228, 188))
    for i, tile in enumerate(tiles):
        r, c = divmod(i, cols)
        canvas.paste(tile, (8 + c * (w + 8), head + 8 + r * (h + 8)))
    canvas.save(out_path, quality=88)
    return tiles[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--out")
    ap.add_argument("--frames", type=int, default=8)
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--width", type=int, default=360)
    args = ap.parse_args()
    folder = Path(args.folder)
    out = Path(args.out) if args.out else folder / "avaliacao"
    out.mkdir(parents=True, exist_ok=True)
    videos = sorted(v for v in folder.glob("*.mp4") if not re.search(r"_preview$", v.stem))
    firsts = []
    with tempfile.TemporaryDirectory() as tmp:
        for v in videos:
            firsts.append(sheet(v, args.frames, args.cols, args.width, out / f"{v.stem}.jpg", tmp))
            print("ok", out / f"{v.stem}.jpg")
    if firsts:
        w, h = firsts[0].size
        cols = min(len(firsts), 6)
        rows = (len(firsts) + cols - 1) // cols
        ov = Image.new("RGB", (cols * w + (cols + 1) * 8, rows * h + (rows + 1) * 8), (24, 24, 24))
        for i, (v, im) in enumerate(zip(videos, firsts)):
            r, c = divmod(i, cols)
            ov.paste(label(im.copy(), v.stem[:2], ImageFont.truetype(str(FONT), 22)), (8 + c * (w + 8), 8 + r * (h + 8)))
        ov.save(out / "00-geral.jpg", quality=88)
        print("ok", out / "00-geral.jpg")


if __name__ == "__main__":
    main()
