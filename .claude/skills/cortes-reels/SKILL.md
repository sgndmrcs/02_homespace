---
name: cortes-reels
description: Gera cortes verticais (Reels/Shorts 9:16) de homilias, pregações e vídeos falados a partir de um link do Google Drive ou arquivo local — transcreve com timestamps por palavra, localiza os trechos pelo texto, aplica jump cuts nas pausas, legenda palavra a palavra com palavras-chave em destaque, gancho no topo e áudio normalizado para Instagram. Use quando o usuário pedir cortes, Reels, Shorts ou clipes de um vídeo.
---

# Cortes para Reels

Pipeline: **baixar → checar áudio (e tratar, se precisar) → transcrever → escolher trechos → localizar → prévia → render final → entregar**.

Dependências (instalar se faltarem):

```bash
pip install -q faster-whisper fonttools pillow opencv-python-headless   # ffmpeg já vem no ambiente
```

## 1. Baixar o vídeo

Arquivos de vídeo costumam ter GBs — **não** use `download_file_content` do conector do Drive
(ele devolve base64 no contexto). Se o link for público/compartilhado, baixe direto com retomada:

```bash
ID=<id-do-arquivo>   # o trecho entre /d/ e /view no link
curl -sS -L -C - --retry 5 -o video.MOV \
  "https://drive.usercontent.google.com/download?id=$ID&export=download&confirm=t"
```

Rode em background e salve no scratchpad (não no repositório). Use `get_file_metadata` para saber o tamanho.

## 1b. Checar o áudio — tratamento padrão quando necessário

```bash
python3 .claude/skills/cortes-reels/scripts/enhance_audio.py video.MOV --out work/ --check
```

Se o resultado for **TRATAR** (piso de ruído acima de −45 dBFS, comum em celular gravando a caixa da igreja), gere o áudio tratado
no **perfil padrão `equilibrado`** (aprovado pelo usuário) e aponte o `clips.json` para ele:

```bash
bash .claude/skills/cortes-reels/scripts/setup_denoise.sh /scratchpad/denoise
python3 .claude/skills/cortes-reels/scripts/enhance_audio.py video.MOV --out work/ --denoise /scratchpad/denoise --video none
# → work/<nome>_equilibrado_audio_melhorado.wav ; no clips.json: "audio": "work/<nome>_equilibrado_audio_melhorado.wav"
```

Com `"audio"`, o render usa esse WAV no lugar do som do vídeo, com ganho linear até −14 LUFS e limitador nos picos.
Transcreva a partir do vídeo original (o Whisper lida bem com o ruído, e a linha do tempo é a mesma).

## 2. Transcrever (timestamps por palavra)

```bash
python3 .claude/skills/cortes-reels/scripts/transcribe.py video.MOV --out work/ --model medium \
  --vocab "Padre Fulano"      # nomes deste vídeo: padre, paróquia, comunidade
```

Gera `work/transcript.txt` (legível, com [mm:ss]) e `work/transcript.json` (palavras com tempo).
`medium` em CPU leva aproximadamente o tempo real do áudio; `small` é ~3x mais rápido e um pouco menos preciso.
**Nomes:** passe em `--vocab` só os nomes deste vídeo (o do padre, da paróquia). Eles valem o vídeo inteiro.
Não passe listas longas: com os 31 termos bíblicos de `vocabulario.txt`, o Whisper trocou pontos por vírgulas e errou
"dificuldades" → "dificultades"; com só "Padre Marcos", o texto ficou idêntico ao sem vocabulário.
A lista bíblica serve para outra coisa: o `make_clips.py` confere a grafia das legendas contra ela (seção 4).

## 3. Escolher os trechos

Leia `transcript.txt` inteiro e escolha os trechos (o usuário quer a sua avaliação editorial, não só a dele).

Preferência da casa: **trechos com contexto, de até 1:30** (normalmente de 50 s a 1:30), que funcionem sozinhos.
- Começam onde a ideia começa: uma pergunta, uma afirmação forte ou o início do raciocínio.
  Nada de começar no meio ("e então...", "de modo que...").
- Terminam numa frase conclusiva.
- Mantêm a frase de preparação que dá sentido ao ponto alto, em vez de recortar só a frase de efeito.
  Trechos curtos demais (20–40 s, sem contexto) foram reprovados.

Para cada trecho, registre `title` (o título do card na página de entrega), `hook` (texto da capa) e `caption` (texto do post).
Se o usuário já trouxer os trechos, use o texto dele como `start_text`/`end_text`.

## 4. Montar `clips.json` e localizar

```json
{
  "video": "/caminho/video.MOV",
  "transcript": "work/transcript.json",
  "style": {"hook_seconds": null},
  "clips": [
    {"id": "01-natal", "start_text": "Natal não é só uma noite", "end_text": "vem ao nosso encontro",
     "hook": "Natal não é só uma ceia...", "highlight": ["mudança de mentalidade"],
     "tighten": false, "caption": "Legenda do post com #hashtags"}
  ],
  "vocab": ["Padre Fulano"]
}
```

```bash
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out cortes/ --find-only
```

Confira `match` (0–1) de cada corte. Abaixo de 0.7 → o texto não bate com a fala; abra o
`transcript.txt`, ajuste `start_text`/`end_text` ou force `"start"`/`"end"` (segundos).
Confira também se o texto impresso termina na última palavra esperada.

**Nomes a conferir:** o script compara as palavras com maiúscula de cada corte com `vocabulario.txt` + `"vocab"` e avisa
quando uma fica parecida com um nome, mas escrita diferente (`⚠ conferir nomes: Zaqueo ≈ Zaqueu, Marco ≈ Marcos`).
Se for erro, corrija com `fix_text`. Acrescente ao `vocabulario.txt` os nomes que aparecerem com frequência.

Para tirar um trecho do meio (o "(...)" de uma citação), use `remove` dentro do corte, também por texto:

```json
"remove": [{"start_text": "primeiras palavras a remover", "end_text": "últimas palavras a remover"}]
```

Não passe de 1:30. Se o trecho ficar longo, comece um pouco depois (sem perder o contexto) em vez de usar `remove` no meio da fala.

O corte sempre começa com maiúscula e termina em ponto, mesmo quando a fala continua depois da última palavra
(o script ajusta sozinho).

Para corrigir só o texto da legenda (o áudio continua igual), use `fix_text`:

```json
"fix_text": [{"from": "Deus ele quer curar", "to": "Deus quer curar"}]
```

Pausas e silêncios de reflexão (ex.: o padre se volta para o crucifixo) **não** são cortados por padrão:
dão tempo ao público de processar a mensagem. Só remova se o usuário pedir.

## 5. Prévia, conferência e render final

```bash
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out cortes/ --preview   # 540x960 rápido
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out cortes/              # final 1080x1920
python3 .claude/skills/cortes-reels/scripts/contact_sheet.py cortes/                            # prints + conferência
```

Cada corte sai com `ID.mp4`, `ID.ass`, **`ID.srt`** (a mesma legenda em texto, com os mesmos cartões e tempos, para
ajustar no CapCut ou subir como legenda separada) e `ID_legenda.txt`.

O render final **mede o MP4 pronto** e imprime `áudio −14.6 LUFS, pico −1.6 dBTP  ok` (também vai para `report.json`).
Fora de −14 ± 1 LUFS ou com pico acima de −1 dBTP, aparece `⚠`: investigue antes de entregar.

**Padrão visual da casa** (definido pelo usuário a partir de prints de referência — não mude sem pedido):
legenda **discreta**, que acompanha a fala sem se destacar.
- Fonte **Georgia Bold Italic**, cor **#f8e4bc** (creme), contorno preto fino, sem sombra.
- Letras normais (sem caixa alta), **com pontuação** (dá cara profissional).
- Tamanho 112, espaçamento 0, linhas juntas (66 px entre linhas — 58 encostava acentos nas descendentes), bloco centrado em y≈1170 de 1920.
- Sem destaque de palavras-chave (as expressões de `highlight` só não são partidas), sem animação, sem gancho no vídeo.

A Georgia é da Microsoft e não vem no Linux; sem ela instalada, o script usa a **Gelasio**
(equivalente métrica da Georgia, licença OFL), que já está em `fonts/` e é passada ao libass via `fontsdir`.
Como a Gelasio é mais leve que a Georgia, o traço é engrossado (`fatten`: contorno creme por cima do preto) —
calibrado lado a lado com o print de referência. Para usar a Georgia original, coloque os `.ttf` licenciados em `fonts/`.

Ajustes em `"style"` (todos opcionais): `font`, `bold`, `italic`, `text_color`/`outline_color` (hex `#rrggbb`),
`outline`, `fatten`, `caption_size`, `letter_spacing`, `line_gap`, `caption_center_y`, `caption_side_margin`,
`uppercase`, `highlight_keywords` (+ `keyword_color`, `keyword_italic`), `pop`, `show_hook`.

## O que o render faz

- Corte preciso no tempo das palavras, com folga de 0.12 s antes e 0.35 s depois.
- `tighten: false` é o **padrão da casa**: a fala fica natural, sem jump cuts. O usuário achou os cortes de pausa agressivos.
  `tighten: true` remove pausas maiores que `max_gap` (padrão 0.45 s), mantendo 0.15 s de respiro.
  Use só se o usuário pedir um corte mais dinâmico, e com `max_gap` de 1.0 s ou mais.
- Seleção dos trechos com `select`/`aselect` num único fluxo (trim+concat em 4K estoura a memória).
- Reduz para 1080x1920 antes de converter iPhone HDR (HLG/Dolby Vision) → SDR bt709 (senão fica lavado no Instagram).
  ~1,5 min de render por corte de 30–40 s a partir de 4K HEVC em 4 CPUs.
- Legenda fora do rosto e das zonas do Reels: conferido automaticamente pelo `contact_sheet.py` (seção "Prints de avaliação").
- 1080x1920, 30 fps, H.264 CRF 18, AAC 192k, `+faststart`.
- Áudio sem tratamento: passa-alta 70 Hz + `loudnorm` −14 LUFS / −1 dBTP. Com `"audio"` (tratado): ganho linear + limitador.
- Depois do render: mede loudness e pico real do MP4 pronto, e grava o `.srt`.
- Legenda: cartões de até 2 linhas; cada linha é um evento posicionado (controla o espaço entre linhas).
  A fala é dividida em frases (pontuação final ou pausa > 0.4 s) e cada frase é repartida no menor número de
  cartões equilibrados: fecha cartão em vírgula, nunca termina linha/cartão em palavra fraca (de, que, os, você...),
  evita palavra solta, só divide em 2 linhas se não couber em 1, e não quebra expressões de `highlight` curtas.
- Gancho: por padrão NÃO vai no vídeo (`show_hook: false`); sai no `_legenda.txt` para usar como texto da capa. Com `show_hook: true`, aparece em Georgia creme sobre caixa escura no topo.

## Melhorar o áudio (voz com ruído, eco ou grave embolado)

Use quando o áudio original estiver ruim, por exemplo um celular gravando o som da caixa da igreja.

```bash
bash .claude/skills/cortes-reels/scripts/setup_denoise.sh /scratchpad/denoise      # uma vez por sessão (~2 min)
python3 .claude/skills/cortes-reels/scripts/enhance_audio.py video.MOV --out saida/ \
  --denoise /scratchpad/denoise --video 1080 --ab 22,42
```

- **IA:** DeepFilterNet3 (CPU, ~10 s para 3 min de áudio) tira o ruído de fundo e parte do eco.
  Os pesos vêm do espelho `fal/DeepFilterNet3` no Hugging Face, porque o download padrão (GitHub) é bloqueado aqui.
- **Perfis (`--perfil`):** definem quanto a IA pode tirar e como o áudio é finalizado.
  - `natural`: a IA tira até 10 dB, só −2 dB em 300 Hz, sem compressor.
  - `equilibrado` (**padrão, escolhido pelo usuário no teste A/B**): até 15 dB, +1 dB em 3,5 kHz,
    compressor 1,5:1 bem suave.
  - `limpo`: até 20 dB, com a mesma finalização do `equilibrado`.
  - `forte`: IA sem limite, compressor 3:1. O usuário achou robótico ("voz muito comprimida") e **reprovou**.
    Não use como padrão.
- **Volume final:** ganho linear até −14 LUFS + limitador só nos picos (−2,5 dBFS; com 0,84/−1,5 dBFS o AAC deixava o pico real em −0,6 dBTP, acima do −1 recomendado).
  Nunca use `loudnorm` dinâmico em voz tratada: ele achata a dinâmica.
- **Escolha pelo ouvido:** gere os perfis com `--video none --ab início,fim` e publique uma página de comparação
  com os trechos no mesmo volume (−16 LUFS). O usuário escolhe, e só depois renderize o vídeo com o perfil escolhido.
- **Opções de vídeo:**
  - `--video 1080` gera o vídeo 1080x1920 igual aos Reels.
  - `--video copy` mantém o vídeo original sem recompressão (.mov, arquivo grande).
  - `--video none` gera só o áudio.
- **`--ab início,fim`:** gera trechos antes/depois em WAV. Na página de entrega, o campo
  `"ab": {"antes": ..., "depois": ...}` do `meta.json` mostra o comparativo.
- **Confira** o piso de ruído nas pausas (RMS em janelas de 0,5 s, percentil 10) e o espectrograma antes e depois.
  Na homilia de teste (IMG_8626), o piso caiu de −34 dB para cerca de −62 dB.
- **Nos cortes:** veja a seção 1b. Com `"audio"` no `clips.json`, o `make_clips.py` usa o WAV tratado.

## Prints de avaliação

```bash
python3 .claude/skills/cortes-reels/scripts/contact_sheet.py cortes/   # → cortes/avaliacao/*.jpg
```

Confere **todas** as legendas de cada corte, no meio de cada uma:
- **Rosto:** detector YuNet (`models/face_detection_yunet_2023mar.onnx`, ~230 KB, licença MIT, do OpenCV Zoo
  no Hugging Face). Pega o maior rosto, ignora a imagem do crucifixo e amplia a caixa para testa, boca e queixo.
- **Legenda:** a área exata vem do próprio `.ass` desenhado sobre fundo preto.
- **Zonas do Reels** (em 1080x1920), onde a interface do Instagram cobre o vídeo no celular:
  - topo: 220 px;
  - rodapé: 420 px (perfil, texto do post, áudio);
  - coluna de botões: 130 px à direita, de y=1000 até o rodapé.

Avisos impressos, por exemplo `1:11.0  zona botões (+20 px)  «Esses ventos contrários, / essa suposta»`.
Também saem em `avaliacao/conferencia.json`.

Folhas `avaliacao/ID.jpg`: 8 quadros com rosto (verde, ou vermelho se coberto), legenda (amarelo) e zonas (vermelho claro).
Também gera `00-geral.jpg`. Olhe as folhas antes de entregar: quebra estranha, palestrante de costas.

**Situação no estilo aprovado** (IMG_8627, 305 legendas):
- O rosto foi achado em todas, e nenhuma legenda o cobre.
- 23 legendas (as mais largas) encostam até 20 px na coluna de botões, porque a borda direita fica em x=970.
  Isso foi levado ao usuário; só mude `caption_side_margin` (hoje 110) se ele pedir.

## Entregar

Os MP4 aprovados são entregues **exatamente como foram gerados**: nunca recomprima para caber num limite
(o usuário recusou perder qualidade). O envio pelo chat (`SendUserFile`) não funcionou para arquivos de 27–43 MB
(não baixava nem tocava), e o conector do Drive só aceita uploads de até 10 MB.

Caminho aprovado: **página privada (Artifact) de entrega**.

```bash
python3 .claude/skills/cortes-reels/scripts/delivery_page.py clips.json cortes/ --out pagina/ \
  --subtitle "Homilia do Padre X · 6 Reels em 1080×1920."
```

- Gera `cortes-aprovados.html` (modelo em `entrega/pagina.html`), `meta.json`, `capas/` e `partes/`.
  O título de cada card vem de `"title"` no `clips.json`; o gancho e o texto do post vêm de `_legenda.txt`.
- Os pedaços de 12 MiB existem **só para o transporte** (um Artifact aceita até 15 MB por arquivo). A página junta
  os pedaços, confere o SHA-256 e entrega **um único MP4 inteiro por corte**, idêntico ao aprovado. Explique isso ao
  usuário com essas palavras: ele não quer vídeos "divididos".
- Diga ao usuário para abrir o link **no Safari ou no navegador do computador**, não no app do Claude.
  No app, a página recebeu a 0,1 MB/s; no Safari, a velocidade ficou boa. Esse é o padrão aprovado.
- Publicar com a ferramenta Artifact:
  - Primeira publicação: `capabilities: {"downloads": true}`, `icon: "video"`, `root: pagina/`, com o html, `meta.json`,
    as capas e os pedaços que couberem em 64 MB.
  - Cada pedaço vai com `{"from": ..., "contentType": "video/mp4"}`, porque `.bin` puro é recusado.
  - Os demais pedaços vão em publicações seguintes no mesmo `file_path` (arquivos omitidos são mantidos).
  - Confira com `action: "list", scope: "files"`.
- Uma página guarda no máximo **256 MB**. Cortes de até 1:30 somam uns 60–95 MB cada, então divida-os em várias páginas com
  `--only id1,id2,...` (ex.: 3 páginas para 8 cortes). Dê a cada página um nome de arquivo e um `<title>` próprios ("parte 1 de 3").
- **Limite diário: 200 arquivos enviados por dia** (todas as páginas somadas; zera à meia-noite UTC). Dez cortes de 1:30
  dão umas 87 partes. Se o limite estourar no meio, publique o resto depois da meia-noite UTC e avise o usuário qual corte
  ainda não está completo. Prefira enviar cortes inteiros primeiro, para não deixar vários pela metade.

- `*_legenda.txt` e `*.srt` → são pequenos: envie pelo chat (`SendUserFile`) ou suba para o Drive (pasta `cortes-aprovados`). Se o vídeo original for de outra conta, a pasta dele pode não ser gravável: pergunte onde criar.
- Se a música de fundo for desejada, adicione depois no próprio Instagram (evita problemas de direitos autorais).
- Nunca faça commit dos vídeos no repositório (limite de 100 MB do GitHub); só scripts e `clips.json`.
