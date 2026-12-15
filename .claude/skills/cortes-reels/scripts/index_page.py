#!/usr/bin/env python3
"""Página-índice das entregas: um card por corte, com capa, duração e o link da página (parte N) onde ele está.

Uso:
    python3 index_page.py clips.json cortes/ paginas.json --out indice/ --title "Cortes · Homilia IMG_8942" \
        [--subtitle "..."] [--review gem/revisao/]

paginas.json: {"1": {"url": "https://claude.ai/artifact/...", "clips": ["01-..."]}, ...}
Com --review, mostra a nota e o veredito do Gemini de cada corte (gem/revisao/ID.json).
Gera indice/index.html e indice/capas/*.jpg. Publique com publish_files (sem capability: só links).
"""
import argparse
import html
import json
import subprocess
from pathlib import Path


def duration(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips")
    ap.add_argument("folder")
    ap.add_argument("pages")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="Cortes")
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--review")
    a = ap.parse_args()
    cfg = json.loads(Path(a.clips).read_text())
    pages = json.loads(Path(a.pages).read_text())
    where = {cid: (int(n), p["url"]) for n, p in pages.items() for cid in p["clips"]}
    total = len(pages)
    out = Path(a.out)
    (out / "capas").mkdir(parents=True, exist_ok=True)
    rows = []
    for i, c in enumerate(cfg["clips"], 1):
        mp4 = Path(a.folder) / f"{c['id']}.mp4"
        cover = f"capas/{c['id']}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(c.get("cover_time", 3)), "-i", str(mp4),
                        "-frames:v", "1", "-vf", "scale=240:-2", "-q:v", "4", str(out / cover)], check=True)
        d = duration(mp4)
        n, url = where.get(c["id"], (None, None))
        rev = ""
        if a.review and (Path(a.review) / f"{c['id']}.json").exists():
            r = json.loads((Path(a.review) / f"{c['id']}.json").read_text())
            rev = f' · <span class="rev">Gemini: {html.escape(str(r.get("nota", "")))}/10</span>'
        link = (f'<a class="go" href="{html.escape(url)}">Abrir parte {n} de {total}</a>' if url
                else '<span class="go off">Página ainda não publicada</span>')
        rows.append(f'''<li class="row">
  <img src="{cover}" alt="Capa do corte {i}" width="120" height="213" loading="lazy">
  <div class="txt"><span class="n">{i:02d}</span><h2>{html.escape(c.get("title", c["id"]))}</h2>
    <p class="hook">{html.escape(c.get("hook", ""))}</p>
    <p class="meta">{int(d // 60)}:{int(d % 60):02d} · {mp4.stat().st_size / 1e6:.0f} MB {rev}</p></div>
  {link}
</li>''')
    page = f'''<!DOCTYPE html>
<html lang="pt-BR">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(a.title)}</title>
<meta name="claude:search" content="Índice de cortes verticais para Reels de uma homilia: uma lista com capa, título, texto da capa, duração e o link da página onde cada vídeo pode ser assistido e baixado. Lista vertical de cards, como um sumário de entregas.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Gelasio:ital,wght@1,700&family=Inter:wght@400;600&display=swap" rel="stylesheet">
<style>
/* VOICE sereno, litúrgico (Advento: roxo e creme, como a legenda dos cortes)
   IDEA sumário de um livreto de missa: cada corte uma entrada, com a capa à esquerda
   PICTURE as próprias capas dos cortes, em coluna
   COLOUR creme e roxo do Advento, dourado só no foco; TYPE Gelasio itálico + Inter
   LAYOUT coluna única de até 860px; no celular a capa fica menor e o botão desce */
:root{{color-scheme:light dark;--bg:light-dark(#fbf4e6,#24132b);--card:light-dark(#fffaf0,#2f1a38);--ink:light-dark(#2e1636,#f8e4bc);--soft:light-dark(#6d5a72,#cdb9a0);--line:light-dark(#e6d6bd,#4a2d55);--violet:light-dark(#5b2470,#b98ad0);--gold:light-dark(#8a6400,#f2c75c);--btn:light-dark(#5b2470,#f8e4bc);--btnInk:light-dark(#fff8ea,#24132b)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif;overflow-x:clip}}
main{{max-width:860px;margin:0 auto;padding:clamp(28px,5vw,56px) max(5vw,16px)}}
h1{{font:italic 700 clamp(32px,5vw,48px)/1.05 Gelasio,Georgia,serif;margin:0 0 10px;text-wrap:balance}}
.lead{{color:var(--soft);margin:0 0 8px;max-width:62ch}}
.tip{{font-size:14px;color:var(--soft);margin:0 0 28px}}
ol{{list-style:none;margin:0;padding:0;display:grid;gap:14px}}
.row{{display:grid;grid-template-columns:120px minmax(0,1fr) auto;gap:18px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 16px 12px 12px}}
.row img{{width:120px;height:auto;aspect-ratio:9/16;object-fit:cover;border-radius:8px;background:#000}}
.n{{font:600 13px Inter,sans-serif;color:var(--violet)}}
h2{{font:italic 700 22px/1.15 Gelasio,Georgia,serif;margin:2px 0 4px}}
.hook{{margin:0;font-size:15px}}
.meta{{margin:4px 0 0;font-size:14px;color:var(--soft)}}
.rev{{white-space:nowrap}}
.go{{display:inline-flex;align-items:center;min-height:44px;padding:10px 16px;border-radius:10px;background:var(--btn);color:var(--btnInk);font:600 15px Inter,sans-serif;text-decoration:none;white-space:nowrap}}
.go:focus-visible{{outline:3px solid var(--gold);outline-offset:2px}}
.go.off{{background:transparent;color:var(--soft);border:1px solid var(--line)}}
@media(max-width:600px){{.row{{grid-template-columns:84px minmax(0,1fr)}}.row img{{width:84px}}.go{{grid-column:1/-1;justify-content:center}}}}
</style>
<main>
<h1>{html.escape(a.title)}</h1>
<p class="lead">{html.escape(a.subtitle)}</p>
<p class="tip">Abra os links no Safari ou no navegador do computador. Em cada página, o botão entrega um único MP4 inteiro por corte, exatamente como foi aprovado.</p>
<ol>
{"".join(rows)}
</ol>
</main>
</html>
'''
    (out / "index.html").write_text(page)
    print("ok", out / "index.html", len(rows), "cortes")


if __name__ == "__main__":
    main()
