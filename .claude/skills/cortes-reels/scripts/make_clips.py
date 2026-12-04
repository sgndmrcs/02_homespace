#!/usr/bin/env python3
"""Localiza trechos na transcrição e renderiza Reels 9:16 com legenda palavra a palavra.

Uso:
    python3 make_clips.py clips.json --out PASTA [--only ID ...] [--preview] [--find-only]

clips.json:
{
  "video": "/caminho/video.MOV",
  "transcript": "/caminho/transcript.json",
  "style": {"hook_seconds": null, "keyword_color": "&H0000D7FF"},
  "clips": [
    {
      "id": "01-natal",
      "start_text": "primeiras palavras do trecho",
      "end_text": "últimas palavras do trecho",
      "hook": "Texto do gancho no topo",
      "highlight": ["mudança de mentalidade"],
      "tighten": true,                 # corta pausas de respiração (jump cuts)
      "max_gap": 0.45,                 # pausa máxima mantida quando tighten=true (s)
      "remove": [{"start_text": "...", "end_text": "..."}],  # opcional: trechos do meio a tirar
      "start": 12.3, "end": 45.6       # opcional: força os tempos e ignora a busca
    }
  ]
}
"""
import argparse
import difflib
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

W, H = 1080, 1920


# ---------------------------------------------------------------- texto
def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def tokens(s: str):
    return norm(s).split()


def load_words(transcript_path):
    data = json.loads(Path(transcript_path).read_text())
    words = []
    for seg in data["segments"]:
        for w in seg["words"]:
            t = norm(w["word"])
            if t:
                words.append({**w, "norm": t})
    return words


def best_window(words, query, lo, hi, anchor_end=False):
    """Acha em words[lo:hi] a janela mais parecida com query e devolve (score, índice).

    O índice é refinado pelos blocos que de fato casaram, para tolerar palavras extras
    na fala (ex.: "então") sem perder a primeira/última palavra do trecho.
    """
    n = len(query)
    best = (-1.0, None)
    for i in range(lo, max(lo, hi - n) + 1):
        cand = [w["norm"] for w in words[i:i + n]]
        score = difflib.SequenceMatcher(None, cand, query).ratio()
        if score > best[0]:
            best = (score, i)
    score, i = best
    if i is None:
        return 0.0, None
    a0, a1 = max(lo, i - 4), min(len(words), i + n + 4)
    cand = [w["norm"] for w in words[a0:a1]]
    blocks = [b for b in difflib.SequenceMatcher(None, cand, query, autojunk=False).get_matching_blocks() if b.size]
    if not blocks:
        return score, (i + n - 1 if anchor_end else i)
    if anchor_end:
        b = blocks[-1]
        return score, a0 + b.a + b.size - 1
    return score, a0 + blocks[0].a


def locate(words, clip, search_from=0, hi=None):
    sq = tokens(clip["start_text"])[:10]
    eq = tokens(clip["end_text"])[-10:]
    hi = len(words) if hi is None else hi
    s_score, si = best_window(words, sq, search_from, hi)
    if si is None:
        s_score, si = best_window(words, sq, 0, len(words))
    # o fim fica até ~4 min depois do início
    e_hi = si
    while e_hi < hi and words[e_hi]["start"] - words[si]["start"] < 240:
        e_hi += 1
    e_score, ei = best_window(words, eq, si, e_hi, anchor_end=True)
    return si, ei, s_score, e_score


# ---------------------------------------------------------------- tempo
def keep_intervals(words, idx, tighten, max_gap, pad_in=0.12, pad_out=0.35):
    """Intervalos (tempo original) a manter para as palavras de índices idx (ordenados).

    Corta onde há trecho removido (salto de índice) e, com tighten, nas pausas > max_gap.
    """
    first, last = words[idx[0]], words[idx[-1]]
    prev_end = words[idx[0] - 1]["end"] if idx[0] > 0 else 0.0
    start = max(prev_end + 0.02, first["start"] - pad_in, 0.0) if idx[0] > 0 else max(0.0, first["start"] - pad_in)
    nxt = words[idx[-1] + 1]["start"] if idx[-1] + 1 < len(words) else last["end"] + 1
    end = min(last["end"] + pad_out, max(last["end"] + 0.1, nxt - 0.05))
    ivs = [[start, first["end"]]]
    for pk, k in zip(idx, idx[1:]):
        p, w = words[pk], words[k]
        jump = k != pk + 1
        if jump or (tighten and w["start"] - p["end"] > max_gap):
            after = words[pk + 1]["start"] - p["end"]   # silêncio logo após a palavra anterior
            before = w["start"] - words[k - 1]["end"]   # silêncio logo antes da próxima
            ivs[-1][1] = p["end"] + min(0.15, max(0.0, after / 2))
            ivs.append([w["start"] - min(0.15, max(0.0, before / 2)), w["end"]])
        else:
            ivs[-1][1] = w["end"]
    ivs[-1][1] = end
    return [tuple(iv) for iv in ivs]


def remap(t, ivs):
    acc = 0.0
    for a, b in ivs:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


# ---------------------------------------------------------------- legendas ASS
def ass_ts(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def highlight_flags(clip_words, phrases):
    flags = [False] * len(clip_words)
    seq = [w["norm"] for w in clip_words]
    for p in phrases:
        pt = tokens(p)
        for i in range(len(seq) - len(pt) + 1):
            if seq[i:i + len(pt)] == pt:
                for k in range(i, i + len(pt)):
                    flags[k] = True
    return flags


def build_cards(clip_words, flags, max_words=3, max_chars=20, gap_break=0.35):
    cards, cur = [], []
    for i, w in enumerate(clip_words):
        cur.append(i)
        text = " ".join(clip_words[k]["word"] for k in cur)
        nxt = clip_words[i + 1] if i + 1 < len(clip_words) else None
        in_phrase = nxt is not None and flags[i] and flags[i + 1] and len(cur) < max_words + 2
        brk = (re.search(r"[.,;:?!…]$", w["word"]) or (nxt and nxt["start"] - w["end"] > gap_break)
               or (not in_phrase and (len(cur) >= max_words or len(text) >= max_chars)))
        if not brk and nxt is not None and not flags[i] and flags[i + 1]:
            brk = True  # começa a expressão destacada num cartão novo
        if brk or nxt is None:
            cards.append(cur)
            cur = []
    return cards


FONTS_DIR = Path(__file__).resolve().parent.parent / "fonts"
DEFAULT_STYLE = {
    "font": "Georgia",            # sem Georgia instalada, usa a Gelasio (equivalente métrica, em fonts/)
    "text_color": "#f8e4bc",      # creme
    "keyword_color": "#ffc94a",   # dourado, em itálico
    "keyword_italic": True,
    "uppercase": True,
    "caption_size": 100,
    "hook_size": 70,
    "outline": 5,
    "show_hook": False,           # gancho fora do vídeo: vai no _legenda.txt para usar no texto do próprio Instagram
}


def ass_color(c, alpha="00"):
    """'#rrggbb' → '&HAABBGGRR' (formato ASS). Aceita também uma cor ASS pronta."""
    if c.upper().startswith("&H"):
        return c
    c = c.lstrip("#")
    return f"&H{alpha}{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def resolve_font(name):
    found = subprocess.run(["fc-list", f":family={name}", "family"], capture_output=True, text=True).stdout
    if found.strip():
        return name
    if name.lower() == "georgia":
        return "Gelasio"
    print(f"aviso: fonte '{name}' não encontrada; usando Gelasio", file=sys.stderr)
    return "Gelasio"


def write_ass(path, clip_words, ivs, hook, phrases, style):
    style = {**DEFAULT_STYLE, **style}
    fg = ass_color(style["text_color"])
    kw = ass_color(style["keyword_color"])
    font = resolve_font(style["font"])
    hook_secs = style.get("hook_seconds")
    total = sum(b - a for a, b in ivs)
    flags = highlight_flags(clip_words, phrases)
    cards = build_cards(clip_words, flags)

    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{font},{style['caption_size']},{fg},{fg},&H00000000,&H78000000,"
        f"-1,0,0,0,100,100,1,0,1,{style['outline']},3,2,70,70,{style.get('caption_margin_v', 520)},1",
        f"Style: Hook,{font},{style['hook_size']},{fg},{fg},&H40000000,&H00000000,"
        f"-1,0,0,0,100,100,0,0,3,22,0,8,90,90,{style.get('hook_margin_v', 170)},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook and style["show_hook"]:
        hend = total if not hook_secs else min(total, hook_secs)
        lines.append(f"Dialogue: 1,{ass_ts(0)},{ass_ts(hend)},Hook,,0,0,0,,{ass_escape(hook)}")

    for ci, card in enumerate(cards):
        st = remap(clip_words[card[0]]["start"], ivs)
        last_end = remap(clip_words[card[-1]]["end"], ivs)
        if ci + 1 < len(cards):
            nst = remap(clip_words[cards[ci + 1][0]]["start"], ivs)
            en = nst if nst - last_end < 0.6 else last_end + 0.25
        else:
            en = min(total, last_end + 0.4)
        parts = []
        for k in card:
            word = clip_words[k]["word"]
            word = ass_escape(word.upper() if style["uppercase"] else word)
            ital = "\\i1" if style["keyword_italic"] else ""
            parts.append(f"{{\\c&H{kw[4:]}&{ital}}}{word}{{\\c&H{fg[4:]}&\\i0}}" if flags[k] else word)
        pop = "{\\fscx90\\fscy90\\t(0,90,\\fscx100\\fscy100)}"
        lines.append(f"Dialogue: 0,{ass_ts(st)},{ass_ts(en)},Cap,,0,0,0,,{pop}{' '.join(parts)}")
    Path(path).write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- vídeo
def probe(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,color_transfer,color_primaries,r_frame_rate:stream_side_data=rotation",
                          "-of", "json", video], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)["streams"][0]


def video_chain(info, preview):
    # reduz/recorta primeiro (barato em 10 bits) e só depois converte HDR → SDR em 1080p
    chain = [f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1"]
    if info.get("color_transfer") in ("arib-std-b67", "smpte2084"):  # HDR (iPhone HLG / PQ) → SDR
        tin = "arib-std-b67" if info["color_transfer"] == "arib-std-b67" else "smpte2084"
        chain.append(f"zscale=tin={tin}:pin=bt2020:min=bt2020nc:t=linear:npl=100,format=gbrpf32le,"
                     "zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    return ",".join(chain)


def render(video, ivs, ass_path, out_path, info, preview=False, fps=30):
    seek = max(0.0, ivs[0][0] - 2.0)
    rel = [(a - seek, b - seek) for a, b in ivs]
    # select/aselect num único fluxo: não acumula quadros na memória (trim+concat em 4K estoura a RAM)
    expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in rel)
    ass_arg = str(ass_path).replace(":", "\\:")
    fc = [f"[0:v]select='{expr}',setpts=N/FRAME_RATE/TB,{video_chain(info, preview)},fps={fps},"
          f"ass='{ass_arg}':fontsdir='{FONTS_DIR}'" + (",scale=540:960" if preview else "") + ",format=yuv420p[vo]",
          f"[0:a]aselect='{expr}',asetpts=N/SR/TB,highpass=f=70,loudnorm=I=-14:TP=-1:LRA=11,aresample=48000[ao]"]
    cmd = ["ffmpeg", "-y", "-v", "error", "-stats", "-ss", f"{seek:.3f}",
           "-t", f"{rel[-1][1] + 0.5:.3f}", "-i", video,
           "-filter_complex", ";".join(fc), "-map", "[vo]", "-map", "[ao]",
           "-c:v", "libx264", "-preset", "veryfast" if preview else "slow", "-crf", "28" if preview else "18",
           "-profile:v", "high", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out_path)]
    subprocess.run(cmd, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--preview", action="store_true", help="renderiza 540x960 rápido para conferência")
    ap.add_argument("--find-only", action="store_true", help="só localiza e imprime os tempos")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text())
    style = spec.get("style", {})
    words = load_words(spec["transcript"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(spec["video"])
    report = []
    pos = 0
    for clip in spec["clips"]:
        si, ei, ss, es = locate(words, clip, pos)
        if "start" in clip and "end" in clip:  # tempos forçados manualmente
            si = min(range(len(words)), key=lambda i: abs(words[i]["start"] - clip["start"]))
            ei = min(range(len(words)), key=lambda i: abs(words[i]["end"] - clip["end"]))
            ss = es = 1.0
        pos = si
        idx = list(range(si, ei + 1))
        for rm in clip.get("remove", []):  # trechos internos a remover, também por texto
            ri, rj, rs, re_ = locate(words, rm, si, ei + 1)
            print(f"   remove: {words[ri]['start']:.2f}s → {words[rj]['end']:.2f}s  match {rs:.2f}/{re_:.2f}")
            idx = [k for k in idx if not ri <= k <= rj]
        ivs = keep_intervals(words, idx, clip.get("tighten", False), clip.get("max_gap", 0.45))
        dur = sum(b - a for a, b in ivs)
        clip_words = [words[k] for k in idx]
        text = " ".join(w["word"] for w in clip_words)
        row = {"id": clip["id"], "start": round(ivs[0][0], 2), "end": round(ivs[-1][1], 2),
               "duration_out": round(dur, 1), "cuts": len(ivs) - 1,
               "match_start": round(ss, 2), "match_end": round(es, 2), "text": text}
        report.append(row)
        warn = "  ⚠ conferir" if min(ss, es) < 0.7 else ""
        print(f"\n== {clip['id']}  {row['start']:.2f}s → {row['end']:.2f}s  ({dur:.1f}s, {row['cuts']} cortes)"
              f"  match {ss:.2f}/{es:.2f}{warn}\n{text}", flush=True)
        if args.find_only or (args.only and clip["id"] not in args.only):
            continue
        ass_path = out / f"{clip['id']}.ass"
        write_ass(ass_path, clip_words, ivs, clip.get("hook"), clip.get("highlight", []), style)
        suffix = "_preview" if args.preview else ""
        render(spec["video"], ivs, ass_path, out / f"{clip['id']}{suffix}.mp4", info, args.preview)
        if clip.get("caption") or clip.get("hook"):
            txt = (f"Gancho (texto na tela / capa): {clip['hook']}\n\n" if clip.get("hook") else "") + clip.get("caption", "")
            (out / f"{clip['id']}_legenda.txt").write_text(txt + "\n")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
