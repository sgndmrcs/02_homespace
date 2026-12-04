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
    """Acha a janela de len(query) palavras em words[lo:hi] mais parecida com query."""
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
    return score, (i + n - 1 if anchor_end else i)


def locate(words, clip, search_from=0):
    sq = tokens(clip["start_text"])[:10]
    eq = tokens(clip["end_text"])[-10:]
    s_score, si = best_window(words, sq, search_from, len(words))
    if si is None:
        s_score, si = best_window(words, sq, 0, len(words))
    # o fim fica até ~4 min depois do início
    hi = si
    while hi < len(words) and words[hi]["start"] - words[si]["start"] < 240:
        hi += 1
    e_score, ei = best_window(words, eq, si, hi, anchor_end=True)
    return si, ei, s_score, e_score


# ---------------------------------------------------------------- tempo
def keep_intervals(words, si, ei, tighten, max_gap, pad_in=0.12, pad_out=0.35):
    """Intervalos (tempo original) a manter. Com tighten, remove pausas > max_gap."""
    clip_words = words[si:ei + 1]
    start = max(0.0, clip_words[0]["start"] - pad_in)
    nxt = words[ei + 1]["start"] if ei + 1 < len(words) else clip_words[-1]["end"] + 1
    end = min(clip_words[-1]["end"] + pad_out, max(clip_words[-1]["end"] + 0.1, nxt - 0.05))
    if not tighten:
        return [(start, end)]
    ivs = [[start, clip_words[0]["end"]]]
    for prev, w in zip(clip_words, clip_words[1:]):
        if w["start"] - prev["end"] > max_gap:
            keep = 0.15  # respiro mantido de cada lado do corte
            ivs[-1][1] = prev["end"] + keep
            ivs.append([w["start"] - keep, w["end"]])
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
        if not brk and nxt is not None and not flags[i] and flags[i + 1] and len(cur) >= 2:
            brk = True  # começa a expressão destacada num cartão novo
        if brk or nxt is None:
            cards.append(cur)
            cur = []
    return cards


def write_ass(path, clip_words, ivs, hook, phrases, style):
    kw = style.get("keyword_color", "&H0000D7FF")  # amarelo (BGR)
    font = style.get("font", "Inter")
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
        f"Style: Cap,{font} Black,{style.get('caption_size', 92)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        f"-1,0,0,0,100,100,0,0,1,7,3,2,70,70,{style.get('caption_margin_v', 520)},1",
        f"Style: Hook,{font} ExtraBold,{style.get('hook_size', 62)},&H00FFFFFF,&H00FFFFFF,&HB4000000,&H00000000,"
        f"-1,0,0,0,100,100,0,0,3,22,0,8,90,90,{style.get('hook_margin_v', 170)},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook:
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
            word = ass_escape(clip_words[k]["word"].upper())
            parts.append(f"{{\\c{kw}&}}{word}{{\\c&H00FFFFFF&}}" if flags[k] else word)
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
    chain = []
    if info.get("color_transfer") in ("arib-std-b67", "smpte2084"):  # HDR (iPhone HLG / PQ) → SDR
        chain.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                     "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    chain.append(f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1")
    return ",".join(chain)


def render(video, ivs, ass_path, out_path, info, preview=False, fps=30):
    seek = max(0.0, ivs[0][0] - 2.0)
    rel = [(a - seek, b - seek) for a, b in ivs]
    fc = []
    for k, (a, b) in enumerate(rel):
        fc.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{k}]")
        fc.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{k}]")
    n = len(rel)
    fc.append("".join(f"[v{k}][a{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=1[vc][ac]")
    ass_arg = str(ass_path).replace(":", "\\:")
    fc.append(f"[vc]{video_chain(info, preview)},fps={fps},ass='{ass_arg}'"
              + (",scale=540:960" if preview else "") + ",format=yuv420p[vo]")
    fc.append("[ac]highpass=f=70,loudnorm=I=-14:TP=-1:LRA=11,aresample=48000[ao]")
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
        ivs = keep_intervals(words, si, ei, clip.get("tighten", False), clip.get("max_gap", 0.45))
        dur = sum(b - a for a, b in ivs)
        text = " ".join(w["word"] for w in words[si:ei + 1])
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
        write_ass(ass_path, words[si:ei + 1], ivs, clip.get("hook"), clip.get("highlight", []), style)
        suffix = "_preview" if args.preview else ""
        render(spec["video"], ivs, ass_path, out / f"{clip['id']}{suffix}.mp4", info, args.preview)
        if clip.get("caption"):
            (out / f"{clip['id']}_legenda.txt").write_text(clip["caption"] + "\n")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
