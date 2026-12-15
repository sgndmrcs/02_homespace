#!/usr/bin/env python3
"""Prints de avaliação dos cortes + conferência automática de rosto e zonas do Reels.

Uso:
    python3 contact_sheet.py PASTA_DOS_CORTES [--out PASTA] [--frames 8] [--cols 4] [--width 360]

Para cada X.mp4 com X.ass ao lado:
  - confere TODAS as legendas: no meio de cada uma, acha o rosto (YuNet) e a área da legenda
    (o .ass desenhado sobre fundo preto) e avisa se a legenda cobre o rosto ou entra numa zona
    que a interface do Reels cobre (topo, rodapé, coluna de botões à direita);
  - gera PASTA/avaliacao/X.jpg com 8 quadros, marcando o rosto (verde, ou vermelho se coberto),
    a área da legenda e as zonas do Reels (sombreadas);
  - gera avaliacao/00-geral.jpg (primeira legenda de cada corte) e avaliacao/conferencia.json.
"""
import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SKILL = Path(__file__).resolve().parent.parent
FONT = SKILL / "fonts" / "Gelasio-Bold.ttf"
FONTS_DIR = SKILL / "fonts"
FACE_MODEL = SKILL / "models" / "face_detection_yunet_2023mar.onnx"
W, H = 1080, 1920
SCALE = 2  # análise em 540x960
# Zonas que a interface do Reels cobre no celular (px em 1080x1920)
ZONES = {
    "topo": (0, 0, W, 220),                 # cabeçalho "Reels" / câmera
    "rodapé": (0, H - 420, W, H),           # nome do perfil, texto do post, áudio
    "botões": (W - 130, 1000, W, H - 420),  # curtir, comentar, enviar, mais
}


def ass_cards(ass_path):
    """{(início, fim): [linhas do cartão]} — cada linha do cartão é um evento da camada 0."""
    cards = {}
    for line in Path(ass_path).read_text().splitlines():
        if line.startswith("Dialogue: 0,"):
            parts = line.split(",", 9)
            text = re.sub(r"\{[^}]*\}", "", parts[9])
            cards.setdefault((to_s(parts[1]), to_s(parts[2])), []).append(text)
    return dict(sorted(cards.items()))


def to_s(ts):
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def probe(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=r_frame_rate:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    num, den = d["streams"][0]["r_frame_rate"].split("/")
    return float(d["format"]["duration"]), float(num) / float(den)


def frames_at(args_in, frame_numbers, vf, tmp, tag):
    """Extrai os quadros pedidos numa só passada (select por número de quadro)."""
    ns = sorted(set(frame_numbers))
    sel = "+".join(f"eq(n,{n})" for n in ns)
    pat = Path(tmp) / f"{tag}_%04d.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args_in, "-vf", f"{vf}select='{sel}',scale={W // SCALE}:-2",
                    "-fps_mode", "passthrough", str(pat)], check=True)
    files = sorted(Path(tmp).glob(f"{tag}_*.png"))
    return {n: Image.open(f).convert("RGB") for n, f in zip(ns, files)}


def caption_box(mask):
    """Retângulo da legenda (px em 1080x1920) a partir do .ass desenhado sobre preto."""
    box = mask.convert("L").point(lambda v: 255 if v > 40 else 0).getbbox()
    if not box:
        return None
    pad = 4  # contorno preto não aparece no fundo preto
    return [max(0, box[0] * SCALE - pad), max(0, box[1] * SCALE - pad),
            min(W, box[2] * SCALE + pad), min(H, box[3] * SCALE + pad)]


class Faces:
    def __init__(self):
        import cv2
        import numpy as np
        self.cv2, self.np = cv2, np
        self.det = cv2.FaceDetectorYN.create(str(FACE_MODEL), "", (W // SCALE, H // SCALE), 0.6)

    def __call__(self, img):
        """Maior rosto (px em 1080x1920), ampliado para cobrir testa, boca e queixo; None se não achar."""
        arr = self.cv2.cvtColor(self.np.array(img), self.cv2.COLOR_RGB2BGR)
        self.det.setInputSize((arr.shape[1], arr.shape[0]))
        _, found = self.det.detect(arr)
        if found is None or not len(found):
            return None
        x, y, w, h = max(found, key=lambda f: f[2] * f[3])[:4] * SCALE
        return [int(x - 0.1 * w), int(y - 0.1 * h), int(x + 1.1 * w), int(y + 1.25 * h)]


def overlap(a, b):
    return a and b and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def depth(a, b):
    """Quanto a legenda entra na zona: o menor lado da interseção (px)."""
    return min(min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1]))


def check_clip(video, faces, tmp):
    """Confere cada legenda do corte. Devolve (linhas, quadros por número)."""
    dur, fps = probe(video)
    cards = ass_cards(video.with_suffix(".ass"))
    rows = []
    for (a, b), text in cards.items():
        t = (a + min(b, dur - 0.05)) / 2
        rows.append({"t": round(t, 2), "n": int(round(t * fps)), "texto": " / ".join(text)})
    if not rows:
        return [], {}, dur
    ns = [r["n"] for r in rows]
    frames = frames_at(["-i", str(video)], ns, "", tmp, "v")
    ass = str(video.with_suffix(".ass")).replace(":", "\\:")
    masks = frames_at(["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps}:d={dur:.3f}"], ns,
                      f"ass='{ass}':fontsdir='{FONTS_DIR}',", tmp, "m")
    for r in rows:
        r["legenda"] = caption_box(masks[r["n"]]) if r["n"] in masks else None
        r["rosto"] = faces(frames[r["n"]]) if r["n"] in frames else None
        problems = []
        if overlap(r["legenda"], r["rosto"]):
            problems.append("cobre o rosto")
        for name, z in ZONES.items():
            if overlap(r["legenda"], z):
                problems.append(f"zona {name} (+{depth(r['legenda'], z)} px)")
        r["problemas"] = problems
    return rows, frames, dur


def draw_marks(img, row):
    """Desenha zonas, rosto e legenda num quadro 540x960 (coordenadas em 1080x1920)."""
    img = img.copy()
    shade = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ds = ImageDraw.Draw(shade)
    for z in ZONES.values():
        ds.rectangle([c // SCALE for c in z], fill=(255, 60, 60, 26), outline=(255, 60, 60, 150), width=1)
    img = Image.alpha_composite(img.convert("RGBA"), shade).convert("RGB")
    d = ImageDraw.Draw(img)
    if row.get("legenda"):
        d.rectangle([c // SCALE for c in row["legenda"]], outline=(255, 210, 80), width=2)
    if row.get("rosto"):
        bad = "cobre o rosto" in row["problemas"]
        d.rectangle([c // SCALE for c in row["rosto"]], outline=(255, 40, 40) if bad else (60, 220, 90), width=3)
    return img


def label(img, text, font):
    d = ImageDraw.Draw(img)
    pad = 6
    box = d.textbbox((0, 0), text, font=font)
    d.rectangle([0, 0, box[2] + 2 * pad, box[3] + 2 * pad], fill=(0, 0, 0))
    d.text((pad, pad), text, font=font, fill=(248, 228, 188))
    return img


def sheet(video, rows, frames, dur, n, cols, width, out_path):
    if rows:
        pick = [rows[round(i * (len(rows) - 1) / max(1, n - 1))] for i in range(min(n, len(rows)))]
        pick = list({r["n"]: r for r in pick}.values())
        imgs = [(r, draw_marks(frames[r["n"]], r)) for r in pick if r["n"] in frames]
    else:
        imgs = []
    font = ImageFont.truetype(str(FONT), max(14, width // 18))
    tiles = []
    for r, im in imgs:
        im = im.resize((width, round(im.height * width / im.width)))
        tag = f"{int(r['t'] // 60)}:{r['t'] % 60:04.1f}" + ("  · conferir" if r["problemas"] else "")
        tiles.append(label(im, tag, font))
    if not tiles:
        return None
    w, h = tiles[0].size
    rows_n = (len(tiles) + cols - 1) // cols
    head = max(40, width // 7)
    canvas = Image.new("RGB", (cols * w + (cols + 1) * 8, rows_n * h + (rows_n + 1) * 8 + head), (24, 24, 24))
    title_font = ImageFont.truetype(str(FONT), head // 2)
    bad = sum(1 for r in rows if r["problemas"])
    ImageDraw.Draw(canvas).text((12, head // 4), f"{video.stem}  ·  {dur:.1f}s  ·  {len(rows)} legendas"
                                + (f"  ·  {bad} a conferir" if bad else ""), font=title_font, fill=(248, 228, 188))
    for i, tile in enumerate(tiles):
        r, c = divmod(i, cols)
        canvas.paste(tile, (8 + c * (w + 8), head + 8 + r * (h + 8)))
    canvas.save(out_path, quality=88)
    return tiles[0]


def summary(video, rows):
    found = sum(1 for r in rows if r["rosto"])
    bad = [r for r in rows if r["problemas"]]
    line = f"{video.stem}: {len(rows)} legendas, rosto achado em {found}"
    if not bad:
        return line + " · ok"
    out = [line + f" · ⚠ {len(bad)} a conferir"]
    for r in bad:
        out.append(f"   {int(r['t'] // 60)}:{r['t'] % 60:04.1f}  {', '.join(r['problemas'])}  «{r['texto']}»")
    return "\n".join(out)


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
    videos = sorted(v for v in folder.glob("*.mp4")
                    if not re.search(r"_preview$", v.stem) and v.with_suffix(".ass").exists())
    faces = Faces()
    firsts, report = [], {}
    for v in videos:
        with tempfile.TemporaryDirectory() as tmp:
            rows, frames, dur = check_clip(v, faces, tmp)
            first = sheet(v, rows, frames, dur, args.frames, args.cols, args.width, out / f"{v.stem}.jpg")
        if first:
            firsts.append((v, first))
        report[v.stem] = rows
        print(summary(v, rows), flush=True)
    (out / "conferencia.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    if firsts:
        w, h = firsts[0][1].size
        cols = min(len(firsts), 6)
        rows_n = (len(firsts) + cols - 1) // cols
        ov = Image.new("RGB", (cols * w + (cols + 1) * 8, rows_n * h + (rows_n + 1) * 8), (24, 24, 24))
        for i, (v, im) in enumerate(firsts):
            r, c = divmod(i, cols)
            ov.paste(label(im.copy(), v.stem[:2], ImageFont.truetype(str(FONT), 22)), (8 + c * (w + 8), 8 + r * (h + 8)))
        ov.save(out / "00-geral.jpg", quality=88)
    print("ok", out)


if __name__ == "__main__":
    main()
