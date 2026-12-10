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
      "fix_text": [{"from": "Deus ele quer", "to": "Deus quer"}],  # opcional: corrige só a legenda
      "start": 12.3, "end": 45.6       # opcional: força os tempos e ignora a busca
    }
  ],
  "vocab": ["Padre Fulano"]            # opcional: nomes deste vídeo (somam-se ao vocabulario.txt)
}

Saídas por corte: ID.mp4, ID.ass, ID.srt (a mesma legenda em texto, para CapCut ou legenda separada),
ID_legenda.txt; e report.json com tempos, loudness medida no MP4 final e nomes a conferir.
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


class TextMeasure:
    """Mede a largura real do texto (px) com a fonte da legenda, para encher a linha sem estourar."""

    def __init__(self, font_name, size, fonts_dir, spacing=1, bold=True, italic=False):
        from fontTools.ttLib import TTFont
        from PIL import ImageFont
        variant = ("Bold" if bold else "") + ("Italic" if italic else "") or "Regular"
        path = fonts_dir / f"{font_name}-{variant}.ttf"
        if not path.exists():
            q = font_name + (":bold" if bold else "") + (":italic" if italic else "")
            path = subprocess.run(["fc-match", "-f", "%{file}", q], capture_output=True, text=True).stdout.strip()
        # o libass escala a fonte para que winAscent+winDescent = Fontsize (não o em), então
        # o texto sai bem mais estreito do que o "size" sugere
        tt = TTFont(str(path), lazy=True)
        os2, upm = tt["OS/2"], tt["head"].unitsPerEm
        scale = upm / (os2.usWinAscent + os2.usWinDescent) if os2.usWinAscent else 1.0
        self.font = ImageFont.truetype(str(path), max(1, round(size * scale)))
        self.spacing = spacing

    def __call__(self, text):
        return self.font.getlength(text) + self.spacing * len(text)


# palavras que não devem terminar uma linha/cartão (artigos, preposições, conjunções...)
WEAK = set("""a o as os um uma uns umas de do da dos das em no na nos nas num numa por pelo pela pelos
pelas para pra com sem e ou mas que se nem como ao à aos às sua seu suas seus meu minha não é
eu você nós ele ela lhe me te essa esse esta este""".split())
WEAK = {norm(w) for w in WEAK}  # compara sem acento, como norm(): sem isso "você", "não" e "nós" nunca contavam


def is_weak(word):
    return norm(word) in WEAK and not re.search(r"[,;:.?!…]$", word)


def nobreak_points(idx, flags, runlen):
    """{posição: peso} das quebras dentro de expressões destacadas (curtas ≤3 palavras pesam muito)."""
    return {p: (2.0 if runlen[idx[p]] <= 3 else 0.35)
            for p in range(1, len(idx)) if flags[idx[p - 1]] and flags[idx[p]]}


def run_lengths(flags):
    out, i = [0] * len(flags), 0
    while i < len(flags):
        j = i
        while flags[i] and j + 1 < len(flags) and flags[j + 1]:
            j += 1
        for k in range(i, j + 1):
            out[k] = j - i + 1
        i = j + 1
    return out


def split_lines(words_txt, measure, line_w, nobreak=None):
    nobreak = nobreak or {}
    """Melhor divisão em 1 ou 2 linhas equilibradas; prefere quebrar depois de pontuação.
    Devolve (índice_da_quebra|None, largura_da_linha_mais_larga)."""
    full = measure(" ".join(words_txt))
    if full <= line_w * 0.92 or len(words_txt) < 2:  # cabe numa linha: não divide
        return None, full
    best = (None, float("inf"), full)
    for k in range(1, len(words_txt)):
        w1, w2 = measure(" ".join(words_txt[:k])), measure(" ".join(words_txt[k:]))
        cost = max(w1, w2) + abs(w1 - w2) * 0.15
        if re.search(r"[,;:.?!…]$", words_txt[k - 1]):
            cost -= line_w * 0.12
        if is_weak(words_txt[k - 1]):
            cost += line_w * 0.3
        if k in nobreak:  # quebrar no meio de expressão destacada: proibido se curta, evitado se longa
            cost += line_w * nobreak[k]
        if cost < best[1]:
            best = (k, cost, max(w1, w2))
    if full <= line_w and best[2] > full * 0.62:  # cabe numa linha e a divisão não ajuda muito
        return None, full
    return best[0], best[2]


def build_cards(clip_words, flags, measure, line_w, max_words=10, gap_break=0.4):
    """Divide a fala em cartões de até 2 linhas que enchem bem a largura, sem picotar a frase.

    1. Separa em frases: fim de frase (. ? ! …) ou pausa > gap_break.
    2. Cada frase é dividida no menor número de cartões equilibrados (programação dinâmica),
       preferindo fechar cartões em vírgula e nunca terminando em palavra fraca ("de", "que", "os"...).
    Expressões destacadas nunca são divididas.
    """
    n = len(clip_words)
    units, i = [], 0  # unidades indivisíveis (expressão destacada = 1 unidade)
    while i < n:
        j = i
        # pontuação fecha a unidade: duas expressões vizinhas ("corrigir sem destruir, confrontar sem humilhar")
        # não viram uma só, larga demais para uma linha (em IMG_8942 a linha vazou da tela)
        while flags[i] and j + 1 < n and flags[j + 1] and not re.search(r"[,;:.?!…]$", clip_words[j]["word"]):
            j += 1
        unit = list(range(i, j + 1))
        if len(unit) > 1 and measure(" ".join(clip_words[k]["word"] for k in unit)) > line_w:
            units.extend([k] for k in unit)  # não cabe numa linha: libera a quebra
        else:
            units.append(unit)
        i = j + 1

    phrases, cur = [], []
    for u in units:
        cur.append(u)
        w = clip_words[u[-1]]
        nxt = clip_words[u[-1] + 1] if u[-1] + 1 < n else None
        # pausa só fecha a frase se a palavra antes dela não for fraca ("de Deus, você | é um projeto")
        paused = nxt is not None and nxt["start"] - w["end"] > gap_break and not is_weak(w["word"])
        if re.search(r"[.?!…]$", w["word"]) or nxt is None or paused:
            phrases.append(cur)
            cur = []
    if cur:
        phrases.append(cur)

    cap = 2 * line_w
    runlen = run_lengths(flags)

    def card_cost(us, last):
        idx = [k for u in us for k in u]
        txt = [clip_words[k]["word"] for k in idx]
        if len(idx) > max_words:
            return None
        nb = {p: w for p, w in nobreak_points(idx, flags, runlen).items()
              if not re.search(r"[,;:.?!…]$", txt[p - 1])}  # depois de pontuação a quebra é livre
        k, widest = split_lines(txt, measure, line_w, nb)
        if widest > line_w:
            return None
        width = measure(" ".join(txt))
        cost = 1.0                                   # cada cartão custa: prefere menos cartões
        cost += 0.6 * ((cap - width) / cap) ** 2     # e cartões cheios
        if len(idx) == 1:
            cost += 1.2                              # evita palavra solta
        elif len(idx) == 2 and not last:
            cost += 0.4
        end = txt[-1]
        if not last:
            if re.search(r"[,;:]$", end):
                cost -= 0.35
            elif is_weak(end):
                cost += 2.0
        return cost

    cards = []
    for ph in phrases:
        m = len(ph)
        best = [0.0] + [float("inf")] * m
        back = [0] * (m + 1)
        for e in range(1, m + 1):
            for st in range(e - 1, -1, -1):
                c = card_cost(ph[st:e], e == m)
                if c is None:
                    break  # cartões maiores também não cabem
                if best[st] + c < best[e]:
                    best[e], back[e] = best[st] + c, st
        e, parts = m, []
        while e > 0:
            st = back[e]
            parts.append([k for u in ph[st:e] for k in u])
            e = st
        cards.extend(reversed(parts))
    return cards


FONTS_DIR = Path(__file__).resolve().parent.parent / "fonts"
DEFAULT_STYLE = {
    # Referência do usuário: legenda discreta, que acompanha a fala sem se destacar.
    "font": "Georgia",            # sem Georgia instalada, usa a Gelasio (equivalente métrica, em fonts/)
    "bold": True,
    "italic": True,               # Georgia Bold Italic
    "text_color": "#f8e4bc",      # creme
    "outline_color": "#000000",
    "outline": 2.4,               # contorno preto fino (somado ao engrossamento)
    "fatten": 1.0,                # engrossa a letra (traço creme) — a Gelasio é mais leve que a Georgia Bold Italic
    "shadow": 0,
    "caption_size": 112,          # calibrado contra o print de referência (mesmo tamanho e largura)
    "letter_spacing": 0,
    "line_gap": 66,               # distância entre as linhas (px) — linhas bem juntas
    "caption_center_y": 1170,     # centro vertical do bloco da legenda (de 1920)
    "caption_side_margin": 110,
    "uppercase": False,
    "highlight_keywords": False,  # sem destaque de palavras (não chamar atenção)
    "keyword_color": "#ffc94a",
    "keyword_italic": False,
    "pop": False,                 # sem animação de entrada
    "hook_size": 70,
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
    # as expressões de "highlight" nunca são partidas; só ganham cor se highlight_keywords=True
    flags = highlight_flags(clip_words, phrases)
    color_kw = style["highlight_keywords"]
    side = style["caption_side_margin"]
    line_w = W - 2 * side
    measure = TextMeasure(font, style["caption_size"], FONTS_DIR, style["letter_spacing"],
                          style["bold"], style["italic"])
    cards = build_cards(clip_words, flags, measure, line_w)
    oc = ass_color(style["outline_color"])
    bold, ital = ("-1" if style["bold"] else "0"), ("-1" if style["italic"] else "0")

    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{font},{style['caption_size']},{fg},{fg},{oc},&H80000000,"
        f"{bold},{ital},0,0,100,100,{style['letter_spacing']},0,1,{style['outline']},{style['shadow']},2,{side},{side},0,1",
        f"Style: Hook,{font},{style['hook_size']},{fg},{fg},&H40000000,&H00000000,"
        f"-1,0,0,0,100,100,0,0,3,22,0,8,90,90,{style.get('hook_margin_v', 170)},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook and style["show_hook"]:
        hend = total if not hook_secs else min(total, hook_secs)
        lines.append(f"Dialogue: 1,{ass_ts(0)},{ass_ts(hend)},Hook,,0,0,0,,{ass_escape(hook)}")

    # cada linha do cartão vira um evento posicionado: controla o espaço entre linhas
    # (a altura de linha da fonte é grande demais e deixa a legenda "espaçada")
    srt = []
    gap, cy = style["line_gap"], style["caption_center_y"]
    bottom_2 = cy + gap / 2 + style["caption_size"] * 0.12   # base do bloco de 2 linhas
    pop = "\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)" if style["pop"] else ""
    for ci, card in enumerate(cards):
        st = remap(clip_words[card[0]]["start"], ivs)
        last_end = remap(clip_words[card[-1]]["end"], ivs)
        if ci + 1 < len(cards):
            nst = remap(clip_words[cards[ci + 1][0]]["start"], ivs)
            en = nst if nst - last_end < 0.6 else last_end + 0.25
        else:
            en = min(total, last_end + 0.4)
        texts = [clip_words[k]["word"] for k in card]
        brk, _ = split_lines(texts, measure, line_w, nobreak_points(card, flags, run_lengths(flags)))
        groups = [card] if brk is None else [card[:brk], card[brk:]]
        srt.append((st, en, [" ".join(clip_words[k]["word"] for k in g) for g in groups]))
        for li, grp in enumerate(groups):
            parts = []
            for k in grp:
                word = clip_words[k]["word"]
                word = ass_escape(word.upper() if style["uppercase"] else word)
                if flags[k] and color_kw:
                    it = "\\i1" if style["keyword_italic"] else ""
                    word = f"{{\\c&H{kw[4:]}&{it}}}{word}{{\\c&H{fg[4:]}&\\r}}"
                parts.append(word)
            y = bottom_2 - gap * (len(groups) - 1 - li) - (gap / 2 if len(groups) == 1 else 0)
            pos = f"\\an2\\pos({W // 2},{y:.0f}){pop}"
            txt = " ".join(parts)
            fat = style["fatten"]
            if fat:
                # camada 0: contorno preto (contorno + engrossamento); camada 1: traço creme que engrossa a letra
                lines.append(f"Dialogue: 0,{ass_ts(st)},{ass_ts(en)},Cap,,0,0,0,,"
                             f"{{{pos}\\bord{style['outline'] + fat}}}{txt}")
                lines.append(f"Dialogue: 1,{ass_ts(st)},{ass_ts(en)},Cap,,0,0,0,,"
                             f"{{{pos}\\bord{fat}\\3c&H{fg[4:]}&}}{txt}")
            else:
                lines.append(f"Dialogue: 0,{ass_ts(st)},{ass_ts(en)},Cap,,0,0,0,,{{{pos}}}{txt}")
    Path(path).write_text("\n".join(lines) + "\n")
    write_srt(Path(path).with_suffix(".srt"), srt, style["uppercase"])


def srt_ts(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def write_srt(path, entries, upper=False):
    """Mesmos cartões e tempos da legenda gravada no vídeo, uma linha por linha do cartão."""
    out = []
    for i, (st, en, rows) in enumerate(entries, 1):
        body = "\n".join(r.upper() if upper else r for r in rows)
        out.append(f"{i}\n{srt_ts(st)} --> {srt_ts(en)}\n{body}\n")
    Path(path).write_text("\n".join(out))


def fix_caption_text(clip_words, fixes):
    """Corrige o texto da legenda (o áudio não muda): [{"from": "Deus ele quer", "to": "Deus quer"}].

    O trecho é achado pelas palavras normalizadas; as novas palavras ocupam o mesmo intervalo de tempo.
    Vale para todas as ocorrências. Se "to" não termina em pontuação, mantém a da última palavra original
    ("auto -redimir," → "autorredimir,").
    """
    out = list(clip_words)
    for fx in fixes:
        src = tokens(fx["from"])
        found, i = False, 0
        while i <= len(out) - len(src):
            if [w["norm"] for w in out[i:i + len(src)]] == src:
                dst = fx["to"].split()
                tail = re.search(r"[.,;:?!…]+$", out[i + len(src) - 1]["word"])
                if tail and dst and not re.search(r"[.,;:?!…]$", dst[-1]):
                    dst[-1] += tail.group()
                a, b = out[i]["start"], out[i + len(src) - 1]["end"]
                step = (b - a) / max(1, len(dst))
                new = [{"start": round(a + j * step, 3), "end": round(a + (j + 1) * step, 3),
                        "word": wd, "norm": norm(wd)} for j, wd in enumerate(dst)]
                out[i:i + len(src)] = new
                found, i = True, i + len(new)
            else:
                i += 1
        if not found:
            print(f"   aviso: fix_text não encontrado: {fx['from']!r}", file=sys.stderr)
    return out


def tidy_edges(clip_words):
    """O corte começa com maiúscula e termina em ponto, mesmo quando a fala segue ("hoje," → "hoje.")."""
    out = [dict(w) for w in clip_words]
    if out:
        w = out[0]["word"]
        out[0]["word"] = w[:1].upper() + w[1:]
        last = out[-1]["word"].rstrip(",;:—–- ")
        out[-1]["word"] = last if re.search(r"[.?!…]$", last) else last + "."
    return out


VOCAB_FILE = Path(__file__).resolve().parent.parent / "vocabulario.txt"


def load_vocab(extra=()):
    terms = list(extra)
    if VOCAB_FILE.exists():
        terms += [ln.strip() for ln in VOCAB_FILE.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    return terms


def check_names(clip_words, terms):
    """Palavras com maiúscula parecidas com um nome do vocabulário, mas escritas diferente ("Zaqueo" ≈ "Zaqueu").

    Só avisa: a correção, se for o caso, vai em "fix_text". Compara palavra a palavra (cada parte do nome)."""
    names = {}
    for t in terms:
        parts = t.split()
        for part in parts:
            # nomes compostos: só as partes longas ("Nossa" Senhora pegaria "Nosso")
            if len(norm(part)) >= (6 if len(parts) > 1 else 4):
                names[norm(part)] = part
    seen, out = set(), []
    for w in clip_words:
        n = w["norm"]
        # o Whisper escreve nomes com maiúscula mesmo quando erra a grafia; minúsculas são palavras comuns ("elas" ≠ Elias)
        if len(n) < 4 or not w["word"][:1].isupper() or n in names or n in seen:
            continue
        for key, part in names.items():
            if n + "a" == key or key + "a" == n:  # feminino (Senhor/Senhora), não erro de grafia
                continue
            if key[0] == n[0] and abs(len(key) - len(n)) <= 1 and difflib.SequenceMatcher(None, n, key).ratio() >= 0.8:
                out.append(f"{w['word']} ≈ {part}")
                seen.add(n)
                break
    return out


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


LIMIT = "alimiter=limit=0.75:attack=5:release=50:level=false"  # −2,5 dBFS: depois do AAC o pico real fica ≈ −1,5 dBTP


def clip_loudness(audio, seek, dur, expr):
    """Loudness (LUFS) do trecho selecionado de um WAV já tratado."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{seek:.3f}", "-t", f"{dur:.3f}", "-i", str(audio),
                        "-af", f"aselect='{expr}',asetpts=N/SR/TB,ebur128=framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])


def measure_output(path):
    """Loudness integrada (LUFS) e pico real (dBTP) do MP4 pronto — o que o Instagram vai receber."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-map", "0:a", "-af",
                        "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])
    tp = float(re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", r.stderr)[-1])
    return lufs, tp


def loudness_note(lufs, tp):
    warn = []
    if abs(lufs + 14) > 1:
        warn.append(f"loudness fora de −14±1 LUFS")
    if tp > -1.0:
        warn.append("pico acima de −1 dBTP")
    return f"áudio {lufs:.1f} LUFS, pico {tp:.1f} dBTP" + (f"  ⚠ {'; '.join(warn)}" if warn else "  ok")


def render(video, ivs, ass_path, out_path, info, preview=False, fps=30, audio=None):
    """audio: WAV tratado (enhance_audio.py --video none), na mesma linha do tempo do vídeo. Sem ele, usa o som do vídeo."""
    seek = max(0.0, ivs[0][0] - 2.0)
    rel = [(a - seek, b - seek) for a, b in ivs]
    dur = rel[-1][1] + 0.5
    # select/aselect num único fluxo: não acumula quadros na memória (trim+concat em 4K estoura a RAM)
    expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in rel)
    ass_arg = str(ass_path).replace(":", "\\:")
    fc = [f"[0:v]select='{expr}',setpts=N/FRAME_RATE/TB,{video_chain(info, preview)},fps={fps},"
          f"ass='{ass_arg}':fontsdir='{FONTS_DIR}'" + (",scale=540:960" if preview else "") + ",format=yuv420p[vo]"]
    inputs = ["-ss", f"{seek:.3f}", "-t", f"{dur:.3f}", "-i", video]
    # fades curtos nas pontas: sem eles o limitador deixa passar um estalo nos primeiros ms (pico +0,2 dBTP no IMG_8942)
    total = sum(b - a for a, b in rel)
    fades = f"afade=t=in:d=0.02,afade=t=out:st={max(0.0, total - 0.03):.3f}:d=0.03"
    if audio:
        # áudio tratado: ganho linear até −14 LUFS + limitador nos picos (loudnorm dinâmico deixa a voz robótica)
        gain = -14.0 - clip_loudness(audio, seek, dur, expr)
        inputs += ["-ss", f"{seek:.3f}", "-t", f"{dur:.3f}", "-i", str(audio)]
        fc.append(f"[1:a]aselect='{expr}',asetpts=N/SR/TB,volume={gain:.2f}dB,{LIMIT},{fades},aresample=48000[ao]")
    else:
        fc.append(f"[0:a]aselect='{expr}',asetpts=N/SR/TB,highpass=f=70,loudnorm=I=-14:TP=-1:LRA=11,{fades},aresample=48000[ao]")
    cmd = ["ffmpeg", "-y", "-v", "error", "-stats", *inputs,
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
    ap.add_argument("--subs-only", action="store_true", help="só gera .ass e .srt (confere a legenda sem renderizar)")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text())
    style = spec.get("style", {})
    words = load_words(spec["transcript"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(spec["video"])
    vocab = load_vocab(spec.get("vocab", []))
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
        clip_words = tidy_edges(fix_caption_text([words[k] for k in idx], clip.get("fix_text", [])))
        text = " ".join(w["word"] for w in clip_words)
        row = {"id": clip["id"], "start": round(ivs[0][0], 2), "end": round(ivs[-1][1], 2),
               "duration_out": round(dur, 1), "cuts": len(ivs) - 1,
               "match_start": round(ss, 2), "match_end": round(es, 2), "text": text}
        names = check_names(clip_words, vocab)
        if names:
            row["conferir_nomes"] = names
        report.append(row)
        warn = "  ⚠ conferir" if min(ss, es) < 0.7 else ""
        print(f"\n== {clip['id']}  {row['start']:.2f}s → {row['end']:.2f}s  ({dur:.1f}s, {row['cuts']} cortes)"
              f"  match {ss:.2f}/{es:.2f}{warn}\n{text}", flush=True)
        if names:
            print(f"   ⚠ conferir nomes: {', '.join(names)}", flush=True)
        if args.find_only or (args.only and clip["id"] not in args.only):
            continue
        ass_path = out / f"{clip['id']}.ass"
        write_ass(ass_path, clip_words, ivs, clip.get("hook"), clip.get("highlight", []), style)
        if args.subs_only:
            continue
        suffix = "_preview" if args.preview else ""
        mp4 = out / f"{clip['id']}{suffix}.mp4"
        render(spec["video"], ivs, ass_path, mp4, info, args.preview, audio=spec.get("audio"))
        if not args.preview:
            row["lufs"], row["true_peak"] = measure_output(mp4)
            print(f"   {loudness_note(row['lufs'], row['true_peak'])}", flush=True)
        if clip.get("caption") or clip.get("hook"):
            txt = (f"Gancho (texto na tela / capa): {clip['hook']}\n\n" if clip.get("hook") else "") + clip.get("caption", "")
            (out / f"{clip['id']}_legenda.txt").write_text(txt + "\n")
    # com --only, mantém no report.json os cortes que não foram refeitos nesta rodada
    old = out / "report.json"
    if old.exists():
        done = {r["id"] for r in report}
        cfg_ids = [c["id"] for c in spec["clips"]]
        prev = [r for r in json.loads(old.read_text()) if r.get("id") not in done and r.get("id") in cfg_ids]
        report = sorted(prev + report, key=lambda r: cfg_ids.index(r["id"]))
    old.write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
