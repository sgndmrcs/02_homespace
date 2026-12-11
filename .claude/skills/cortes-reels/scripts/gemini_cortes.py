#!/usr/bin/env python3
"""Segunda opinião do Gemini nos cortes: ele VÊ e OUVE o vídeo (a transcrição só lê o texto).

Uso:
    python3 gemini_cortes.py test
    python3 gemini_cortes.py proxy VIDEO --audio work/<nome>_equilibrado_audio_melhorado.wav --out gem/video720.mp4
    python3 gemini_cortes.py select gem/video720.mp4 work/transcript.txt --out gem/selecao.json [--n 10]
    python3 gemini_cortes.py review clips.json cortes/ --out gem/revisao/

A chave vem de GEMINI_API_KEY (nunca é impressa). Modelo: --model ou GEMINI_MODEL; se der erro de cota
ou sobrecarga, tenta os próximos de FALLBACK. Na chave gratuita os modelos Pro estão com cota zero.

proxy   cópia 720x1280 só com os quadros-chave (~1 por segundo, a mesma taxa com que o Gemini amostra vídeo),
        HDR → SDR, com o áudio tratado. 24 min de 4K HEVC saem em ~5 min (a cópia completa levaria ~1 h).
select  envia a cópia + a transcrição e pede, em JSON, os melhores trechos para Reels pelo que ele vê e ouve
        (emoção, gestos, ênfase) e os problemas de imagem (de costas, fora do quadro, alguém passando, tremida).
        Vídeo inteiro em MEDIA_RESOLUTION_LOW (~100 tokens/s) para caber na cota por minuto.
review  envia cada corte pronto (cópia 720p) e pede nota, problemas com o tempo exato e a capa
        (instante do quadro + texto curto). Grava <id>.json e <id>_capa.jpg (quadro do MP4 final).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

API = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.6-flash", "gemini-flash-latest"]
SDR = ("zscale=tin=arib-std-b67:pin=bt2020:min=bt2020nc:t=linear:npl=100,format=gbrpf32le,"
       "zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def key():
    k = os.environ.get("GEMINI_API_KEY")
    if not k:
        sys.exit("GEMINI_API_KEY não definida")
    return {"x-goog-api-key": k}


def ff(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)


def is_hdr(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer",
                        "-of", "csv=p=0", str(video)], capture_output=True, text=True)
    return r.stdout.strip() in ("arib-std-b67", "smpte2084")


# ---------- Files API ----------
def upload(path, mime="video/mp4"):
    size = Path(path).stat().st_size
    h = {**key(), "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
         "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime}
    r = requests.post(f"{API}/upload/v1beta/files", headers=h, json={"file": {"display_name": Path(path).name}},
                      timeout=60)
    r.raise_for_status()
    url = r.headers["x-goog-upload-url"]
    with open(path, "rb") as f:
        r = requests.post(url, headers={"X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"},
                          data=f, timeout=1800)
    r.raise_for_status()
    info = r.json()["file"]
    while info.get("state") == "PROCESSING":
        time.sleep(5)
        info = requests.get(f"{API}/v1beta/{info['name']}", headers=key(), timeout=60).json()
    if info.get("state") != "ACTIVE":
        sys.exit(f"upload falhou: {info.get('state')} {info.get('error')}")
    print(f"  enviado {Path(path).name} ({size / 1e6:.0f} MB) → {info['name']}", file=sys.stderr)
    return info


def delete(info):
    requests.delete(f"{API}/v1beta/{info['name']}", headers=key(), timeout=60)


# ---------- geração ----------
def generate(parts, model, media_res=None, tries=12):
    cfg = {"responseMimeType": "application/json"}
    if media_res:
        cfg["mediaResolution"] = media_res
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
    models = [model] + [m for m in FALLBACK if m != model]
    last = None
    for attempt in range(tries):
        m = models[attempt % len(models)] if attempt >= 2 else model
        r = requests.post(f"{API}/v1beta/models/{m}:generateContent", headers=key(), json=body, timeout=900)
        if r.status_code == 200:
            d = r.json()
            try:
                txt = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]
                              if not p.get("thought"))
            except (KeyError, IndexError):
                last = f"sem resposta: {json.dumps(d)[:300]}"
                continue
            u = d.get("usageMetadata", {})
            print(f"  {d.get('modelVersion', m)}: {u.get('promptTokenCount')} tokens de entrada, "
                  f"{u.get('candidatesTokenCount')} de saída", file=sys.stderr)
            return parse_json(txt), d.get("modelVersion", m)
        msg = r.json().get("error", {}).get("message", r.text)[:200] if r.text else r.status_code
        last = f"{m} HTTP {r.status_code}: {msg}"
        print("  " + last, file=sys.stderr)
        if r.status_code not in (429, 500, 503, 504):
            break
        time.sleep(min(120, 20 * (attempt + 1)))  # 503 "high demand" pode durar vários minutos
    sys.exit(f"Gemini falhou: {last}")


def parse_json(txt):
    txt = txt.strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt)
    return json.loads(txt)


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


# ---------- comandos ----------
def cmd_test(a):
    r = requests.get(f"{API}/v1beta/models?pageSize=200", headers=key(), timeout=60)
    print("listar modelos: HTTP", r.status_code)
    for m in [a.model] + [x for x in FALLBACK if x != a.model]:
        r = requests.post(f"{API}/v1beta/models/{m}:generateContent", headers=key(), timeout=300,
                          json={"contents": [{"parts": [{"text": "Responda só: ok"}]}]})
        print(f"{m}: HTTP {r.status_code}", "ok" if r.status_code == 200 else r.json()["error"]["message"][:100])


def cmd_proxy(a):
    vf = "scale=720:1280:force_original_aspect_ratio=decrease:flags=bilinear,pad=720:1280:-1:-1"
    if is_hdr(a.video):
        vf += "," + SDR
    tmp = Path(a.out).with_suffix(".video.mp4")
    ff("-skip_frame", "nokey", "-i", a.video, "-an", "-vf", vf, "-fps_mode", "vfr",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", str(tmp))
    src = a.audio or a.video
    ff("-i", str(tmp), "-i", src, "-map", "0:v", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-ac", "1",
       "-b:a", "64k", "-shortest", a.out)
    tmp.unlink()
    print("ok", a.out)


SELECT_PROMPT = """Você é editor de vídeo de uma paróquia católica e trabalha em dupla com outro editor.
Anexei o vídeo de uma homilia gravada no celular (cópia 720p com ~1 quadro por segundo e o áudio tratado)
e a transcrição com tempos [mm:ss] logo abaixo.

Escolha os {n} melhores trechos para Reels do Instagram, considerando o que você VÊ e OUVE, não só o texto:
emoção na voz, ênfase, gestos, olhar para a câmera/assembleia, pausas expressivas, momentos de impacto.

Regras da casa para cada trecho:
- até 90 segundos (normalmente 50 a 90 s), funcionando sozinho, com contexto;
- começa onde a ideia começa (pergunta, afirmação forte, início do raciocínio), nunca no meio ("e então...");
- termina numa frase conclusiva; nunca corta a fala no meio de uma frase;
- mantém a frase de preparação que dá sentido ao ponto alto.

Aponte também, para o vídeo todo, os problemas de imagem com o tempo: padre de costas, fora do quadro ou cortado,
alguém passando na frente, câmera tremendo, foco perdido, luz estourada, zoom, objeto tapando.
Para cada trecho, diga se algum problema de imagem cai dentro dele.

Copie start_text e end_text LITERALMENTE da transcrição (6 a 12 palavras cada), para eu localizar o tempo exato.

Responda só JSON, neste formato:
{{
  "trechos": [
    {{"rank": 1, "inicio": "mm:ss", "fim": "mm:ss", "start_text": "...", "end_text": "...",
      "titulo": "título curto", "gancho": "texto da capa (até 8 palavras)",
      "por_que": "o que se vê e ouve que faz o trecho funcionar (emoção, gesto, ênfase)",
      "momento_forte": "mm:ss", "problemas_imagem": ["mm:ss descrição"], "nota": 0-10}}
  ],
  "problemas_imagem": [{{"inicio": "mm:ss", "fim": "mm:ss", "tipo": "de_costas|fora_do_quadro|alguem_passando|camera_tremendo|foco|luz|outro", "descricao": "..."}}],
  "observacoes": "impressões gerais sobre imagem e som"
}}

TRANSCRIÇÃO:
{transcript}
"""


def cmd_select(a):
    info = upload(a.video)
    try:
        prompt = SELECT_PROMPT.format(n=a.n, transcript=Path(a.transcript).read_text())
        parts = [{"file_data": {"mime_type": "video/mp4", "file_uri": info["uri"]}}, {"text": prompt}]
        res, model = generate(parts, a.model, media_res=a.media_resolution)
    finally:
        delete(info)
    res["_modelo"] = model
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    for t in res.get("trechos", []):
        print(f"{t.get('rank')}. {t.get('inicio')}–{t.get('fim')}  {t.get('titulo')}  (nota {t.get('nota')})")
    print(f"{len(res.get('problemas_imagem', []))} problemas de imagem apontados → {a.out}")


REVIEW_PROMPT = """Você é editor de vídeo de uma paróquia católica e revisa um corte vertical (Reels) já pronto,
antes da publicação. Título: "{title}". Gancho previsto para a capa: "{hook}".
Legenda (o texto queimado no vídeo deve bater com isto; o estilo da casa é discreto, creme, em itálico, sem caixa alta):
{srt}

Seja exigente, como quem vai assinar a publicação: procure ativamente defeitos, por menores que sejam,
e não dê nota 10 por gentileza. Assista e ouça o vídeo inteiro e avalie:
1. começo e fim: começa onde a ideia começa? termina numa frase conclusiva, sem cortar palavra?
2. imagem: padre de costas, fora do quadro, alguém passando, câmera tremendo, foco, luz (com o tempo);
3. legenda: erros de grafia, nomes errados, legenda cobrindo o rosto, dessincronia;
4. som: ruído, eco, volume irregular, palavra cortada;
5. capa: o melhor quadro para a capa (rosto visível, expressão forte, olhos abertos, sem ninguém na frente)
   e um texto curto de capa (até 7 palavras) que dê vontade de assistir.

Responda só JSON:
{{"nota": 0-10, "veredito": "publicar|ajustar|descartar", "resumo": "...",
  "inicio_ok": true, "fim_ok": true,
  "problemas": [{{"tempo": "m:ss", "tipo": "imagem|legenda|som|edicao", "gravidade": "baixa|media|alta", "descricao": "..."}}],
  "capa": {{"tempo_s": 0.0, "motivo": "...", "texto": "...", "alternativas_texto": ["...", "..."]}}}}
"""


def srt_text(p):
    if not p.exists():
        return "(sem .srt)"
    lines = [ln for ln in p.read_text().splitlines() if ln and not ln.isdigit() and "-->" not in ln]
    return " ".join(lines)


def cmd_review(a):
    cfg = json.loads(Path(a.clips).read_text())
    folder, out = Path(a.folder), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    only = set(a.only.split(",")) if a.only else None
    for c in cfg["clips"]:
        if only and c["id"] not in only:
            continue
        mp4 = folder / f"{c['id']}.mp4"
        dst = out / f"{c['id']}.json"
        if dst.exists() and not a.force:
            print(f"{c['id']}: já revisado ({dst})")
            continue
        small = out / f"{c['id']}_720.mp4"
        ff("-i", str(mp4), "-vf", "scale=720:1280", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
           "-c:a", "aac", "-b:a", "96k", str(small))
        print(f"{c['id']}:", file=sys.stderr)
        info = upload(small)
        try:
            prompt = REVIEW_PROMPT.format(title=c.get("title", c["id"]), hook=c.get("hook", ""),
                                          srt=srt_text(folder / f"{c['id']}.srt"))
            parts = [{"file_data": {"mime_type": "video/mp4", "file_uri": info["uri"]}}, {"text": prompt}]
            res, model = generate(parts, a.model, media_res=a.media_resolution)
        finally:
            delete(info)
            small.unlink()
        res["_modelo"] = model
        t = float((res.get("capa") or {}).get("tempo_s") or 3)
        ff("-ss", f"{t:.2f}", "-i", str(mp4), "-frames:v", "1", "-q:v", "2", str(out / f"{c['id']}_capa.jpg"))
        dst.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        probs = res.get("problemas", [])
        print(f"{c['id']}: nota {res.get('nota')} · {res.get('veredito')} · {len(probs)} problemas · "
              f"capa {mmss(t)} «{(res.get('capa') or {}).get('texto', '')}»")
        for p in probs:
            print(f"    {p.get('tempo')} [{p.get('tipo')}/{p.get('gravidade')}] {p.get('descricao')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("test")
    p = sub.add_parser("proxy")
    p.add_argument("video")
    p.add_argument("--audio")
    p.add_argument("--out", required=True)
    p = sub.add_parser("select")
    p.add_argument("video")
    p.add_argument("transcript")
    p.add_argument("--out", required=True)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--media-resolution", default="MEDIA_RESOLUTION_LOW")
    p = sub.add_parser("review")
    p.add_argument("clips")
    p.add_argument("folder")
    p.add_argument("--out", required=True)
    p.add_argument("--only")
    p.add_argument("--force", action="store_true")
    p.add_argument("--media-resolution", default="MEDIA_RESOLUTION_HIGH")
    a = ap.parse_args()
    {"test": cmd_test, "proxy": cmd_proxy, "select": cmd_select, "review": cmd_review}[a.cmd](a)


if __name__ == "__main__":
    main()
