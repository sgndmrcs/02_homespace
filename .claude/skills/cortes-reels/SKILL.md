---
name: cortes-reels
description: Gera cortes verticais (Reels/Shorts 9:16) de homilias, pregações e vídeos falados a partir de um link do Google Drive ou arquivo local — transcreve com timestamps por palavra, localiza os trechos pelo texto, aplica jump cuts nas pausas, legenda palavra a palavra com palavras-chave em destaque, gancho no topo e áudio normalizado para Instagram. Use quando o usuário pedir cortes, Reels, Shorts ou clipes de um vídeo.
---

# Cortes para Reels

Pipeline: **baixar → checar áudio (e tratar, se precisar) → transcrever → escolher trechos → segunda opinião do Gemini → localizar → prévia → render final → conferência + revisão do Gemini → entregar**.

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

## 3b. Segunda opinião do Gemini (vê e ouve o vídeo)

A transcrição só mostra o texto. O Gemini assiste a uma cópia do vídeo e aponta emoção, gestos, ênfase e problemas
de imagem (padre de costas ou fora do quadro, alguém passando, câmera tremendo). Chave em `GEMINI_API_KEY`
(nunca mostre o valor). Script: `scripts/gemini_cortes.py`.

```bash
G=.claude/skills/cortes-reels/scripts/gemini_cortes.py
python3 $G test                                    # conexão e modelos que respondem
python3 $G proxy video.MOV --audio work/<nome>_equilibrado_audio_melhorado.wav --out gem/video720.mp4
python3 $G select gem/video720.mp4 work/transcript.txt --out gem/selecao.json --n 10
```

- **Faça a sua escolha antes de ler a dele** (seção 3), para as duas opiniões serem independentes.
  Depois mostre ao usuário onde concordam e onde não, e feche a lista final juntando as duas.
- **Cópia 720p (`proxy`):** só os quadros-chave do iPhone (~1 por segundo, a mesma taxa com que o Gemini amostra
  vídeo), HDR → SDR, com o áudio tratado. 24 min de 4K HEVC: ~5 min e ~100 MB. A cópia com todos os quadros levaria ~1 h.
- **Cota (chave gratuita):** os modelos Pro estão com cota zero (HTTP 429). Use Flash: padrão `gemini-3.8-flash`
  (às vezes demora ~1 min para responder), com `gemini-3.5-flash` como reserva automática.
  O vídeo inteiro vai em `MEDIA_RESOLUTION_LOW` (~100 tokens/s: 24 min ≈ 136 mil tokens), senão estoura a cota por minuto.
- **Confira o que ele devolve:** no teste (IMG_8942) ele propôs 2 trechos acima de 1:30 e 2 começando no meio da
  frase ("é aquela mancidão...", "não importa quem você é"). Ele é bom em **ritmo e emoção** (achou o arco
  "cansaço → fé sem forças" melhor que a minha divisão em dois) e fraco em **regras da casa** (duração, começo limpo).
  O `start_text`/`end_text` dele é copiado da transcrição, então passa direto no `--find-only`.
- Os problemas de imagem vêm com tempo; confira se algum cai dentro de um corte (em IMG_8942 só havia
  coroinha na frente até 1:09 e alguém passando em 2:21, fora dos cortes).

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

Vale para **todas** as ocorrências do trecho e, se `to` não terminar em pontuação, mantém a da última palavra original
(`"auto -redimir"` → `"autorredimir"` preserva a vírgula). Use também para **pontuar perguntas**: o Whisper costuma
pôr vírgula onde há pergunta (`"foi, onde você está, por quê, porque"` → `"foi: onde você está? Por quê? Porque"`).
Lembre da maiúscula depois do `?`/`.` (`"mais dói, e qual"` → `"mais dói. E qual"`).

Para conferir a legenda sem renderizar (segundos, não minutos):

```bash
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out conf/ --subs-only   # só .ass e .srt
```

**Na dúvida sobre o que foi dito**, pergunte ao Gemini só pelo áudio do trecho (ele ouve melhor que o Whisper
em frase coloquial): em IMG_8942 o Whisper escreveu "defina, Padre, se eu pode definir"; duas leituras do Gemini
(95% de certeza) ouviram "o senhor pode definir", que é o que faz sentido.

Pausas e silêncios de reflexão (ex.: o padre se volta para o crucifixo) **não** são cortados por padrão:
dão tempo ao público de processar a mensagem. Só remova se o usuário pedir.

## 5. Prévia, conferência e render final

```bash
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out cortes/ --preview   # 540x960 rápido
python3 .claude/skills/cortes-reels/scripts/make_clips.py clips.json --out cortes/              # final 1080x1920
python3 .claude/skills/cortes-reels/scripts/contact_sheet.py cortes/                            # prints + conferência
```

Para refazer só alguns cortes: `--only id1 id2` (separados por espaço). O `report.json` mantém os demais.
Antes de um render longo, feche a legenda com `--subs-only` e as correções do Gemini: em IMG_8942 cada rodada
de render de 11 cortes levava ~55 min (0,3× o tempo real, 4K HEVC em 4 CPUs), e três rodadas foram refeitas por
causa de legenda.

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

### Revisão do Gemini e capa

Depois do render e do `contact_sheet.py`, o Gemini assiste a cada corte pronto (cópia 720p só para ele) e devolve
nota, veredito, problemas com o tempo e a **capa** (instante do quadro + texto de até 7 palavras):

```bash
python3 $G review clips.json cortes/ --out gem/revisao/          # → gem/revisao/ID.json e ID_capa.jpg
```

Olhe os `ID_capa.jpg` (olhos abertos, rosto visível). Se aprovar, grave o instante em `"cover_time"` no `clips.json`:
o `delivery_page.py` usa esse quadro como capa do card (sem `cover_time`, usa 3 s).
O texto de capa sugerido entra como `hook` quando for melhor que o seu. Problemas de legenda que ele aponta
(grafia, nome) viram `fix_text`; os de imagem, confira nos prints antes de mexer.

- A revisão usa `MEDIA_RESOLUTION_HIGH` (~280 tokens/s) e pede que ele seja exigente: no modo padrão ele deu
  nota 10 sem apontar nada. Cota gratuita por minuto: ~1 corte por minuto; o script espera e tenta de novo (429/503).
- **O que ela pegou em IMG_8942** (tudo conferido antes de corrigir): palavras que o Whisper do vídeo inteiro pulou
  ou trocou ("João 1, versículo 29"; "o senhor pode" → Whisper "se eu pode"; "o senhor está" → Whisper "você está"),
  uma linha que vazou da tela, "olha," piscando sozinho por 0,4 s, cartão terminando em "você", "têm" sem acento,
  perguntas sem `?`, e uma autocorreção do padre ("recorde aqui, recordo aqui aquele encontro": o Whisper do vídeo
  inteiro guardou só "recorde"; o do trecho ouviu as duas; a legenda ficou com a forma que ele assumiu, "recordo").
- Notas em IMG_8942 depois das correções: 9 a 10 em todos (o 09 subiu de 6,5 para 9 quando a linha parou de vazar).
- **Confira antes de aceitar:** corte o trecho (6–12 s) do áudio e pergunte de novo ao Gemini só com o áudio, e rode
  o Whisper só nesse trecho, no áudio original. Se os dois concordarem, corrija. Ele também inventa: disse "tu consegue"
  onde era "ao seu lado consegue".
- O que ele sempre aponta e não se corrige no corte: ventilador e coroinha nos cantos de baixo (o enquadramento é o do
  celular), pausas de reflexão (regra da casa: ficam), gestos como ajustar os óculos.
- Na dúvida entre duas capas dele, olhe os quadros: em 01 a 2ª sugestão era de perfil; ficou a 1ª (olhando a assembleia).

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
- Fade de 20 ms na entrada e 30 ms na saída do áudio: sem ele, o limitador deixava passar um estalo nos primeiros
  milissegundos (corte 05 de IMG_8942 saiu com pico de +0,2 dBTP; o resto do corte estava em −2,2).
- Depois do render: mede loudness e pico real do MP4 pronto, e grava o `.srt`.
- Legenda: cartões de até 2 linhas; cada linha é um evento posicionado (controla o espaço entre linhas).
  A fala é dividida em frases (pontuação final ou pausa > 0.4 s) e cada frase é repartida no menor número de
  cartões equilibrados: fecha cartão em vírgula, nunca termina linha/cartão em palavra fraca (de, que, os, você...),
  evita palavra solta, só divide em 2 linhas se não couber em 1, e não quebra expressões de `highlight` curtas.
  Palavras fracas são comparadas **sem acento** (até IMG_8942, "você", "não" e "nós" passavam: "de Deus, você / é um
  projeto"). Uma pausa só fecha a frase se a palavra antes dela não for fraca.
  Duas expressões de `highlight` vizinhas não se fundem numa unidade só (em IMG_8942, "corrigir sem destruir, confrontar
  sem humilhar" virou uma linha larga demais e vazou da tela: o Gemini viu "confrontar sem h"). Se uma expressão
  não couber numa linha, ela é liberada para quebrar.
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

**IMG_8942** (11 cortes, 255 legendas; o padre fica mais baixo no quadro, atrás do ambão):
- 37 avisos "cobre o rosto", todos do mesmo tipo: quando ele baixa a cabeça para ler, a caixa do rosto (ampliada
  até abaixo do queixo) encosta no topo da legenda. Nas folhas, boca e olhos ficam livres; nada foi mudado.
- 20 legendas encostam 2–22 px na coluna de botões, como em IMG_8627.
- O script só confere `X.mp4` com `X.ass` ao lado. Para conferir só alguns cortes, faça links dos dois numa pasta.
- O `report.json` com `--only` mantém os cortes antigos, mas a medida de loudness fica só nos refeitos. Para a
  tabela final, meça os MP4 prontos com `ffmpeg -af ebur128=peak=true`.

## Vinheta de abertura (opcional, só quando pedirem)

Testada em IMG_8942; **não faz parte do estilo da casa**: só use se o usuário pedir.
Projeto HyperFrames em `vinheta/` (3 s, 1080x1920, 30 fps): fundo roxo do Advento, "HOMILIA" em dourado,
título do corte em Gelasio Bold Italic creme (palavra a palavra), data embaixo, saída com desfoque.
Precisa das skills `hyperframes` e `hyperframes-cli` (em `.claude/skills/`, copiadas do repositório
heygen-com/hyperframes, licença Apache-2.0), Node 22.19+ e FFmpeg.

```bash
python3 scripts/vinheta.py clips.json CORTES/ --data "10 de dezembro · Advento" [--only ID] [--out PASTA]
```

- Gera `ID_com_vinheta.mp4` ao lado; o MP4 do corte fica intacto e **não é recomprimido**: só a vinheta é
  codificada com os parâmetros do corte, e as duas partes são unidas com `concat -c copy`.
- Áudio: silêncio na vinheta; o som do corte fica no máximo 14 ms adiantado (bloco do AAC), abaixo de meio quadro.
- Render: uns 10 s por corte. Títulos de até 38 caracteres cabem em 2–3 linhas equilibradas (`text-wrap: balance`).
- Sem telemetria: o script define `DO_NOT_TRACK=1` e `HYPERFRAMES_NO_TELEMETRY=1`. Não rode o "usage note"
  (`hyperframes events`) que a skill `hyperframes` pede, a menos que o usuário concorde.
- O guia da HyperFrames lembra que o primeiro segundo de um Reels decide se a pessoa fica: a vinheta adia o padre
  em 3 s. Por isso é opcional.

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
- Os pedaços existem **só para o transporte**. A página junta
  os pedaços, confere o SHA-256 e entrega **um único MP4 inteiro por corte**, idêntico ao aprovado. Explique isso ao
  usuário com essas palavras: ele não quer vídeos "divididos".
- Diga ao usuário para abrir o link **no Safari ou no navegador do computador**, não no app do Claude.
  No app, a página recebeu a 0,1 MB/s; no Safari, a velocidade ficou boa. Esse é o padrão aprovado.
- **Com `publish_files` (servidor claude-artifacts)** — testado em IMG_8942:
  ```bash
  python3 .claude/skills/cortes-reels/scripts/delivery_page.py clips.json cortes/ --out pag1/ --only 01-x \
    --part-mb 30 --part-ext mp4 --html index.html --title "Cortes ... · parte 1 de N" --subtitle "..."
  ```
  - `publish_files` aceita 32 MiB por arquivo e 64 MiB por chamada: pedaços de **30 MiB**, 2 por chamada.
    O tipo vem da extensão, por isso os pedaços são `.mp4` (`.bin` é recusado). A página precisa se chamar `index.html`.
  - 1ª chamada (sem slug): `title`, `icon: "video"`, com `index.html`, `meta.json`, a capa e 2 pedaços.
    As seguintes: `slug` + `base_version` da anterior, só com os pedaços novos (os outros arquivos ficam).
  - Depois do último pedaço: `declare_capabilities` com `{"downloads": {}}` (sem isso o botão Baixar não aparece).
  - Confira com `list_files`: tamanho e sha256 de cada pedaço batem com os locais.
- **Com a ferramenta Artifact antiga:** pedaços de 12 MiB (`--part-mb 12`, limite de 15 MB por arquivo),
  `capabilities: {"downloads": true}`, `root: pagina/`, cada pedaço com `{"from": ..., "contentType": "video/mp4"}`,
  conferência com `action: "list", scope: "files"`.
- Uma página guarda no máximo **256 MiB** (confirmado com `publish_files`: HTTP 422 "manifest total size exceeds 268435456 bytes"). Cortes de até 1:30 somam uns 60–95 MB cada (em IMG_8942, com a parede de pedra
  cheia de textura, 120–205 MB: ~19 Mbit/s no CRF 18), então divida-os em várias páginas com
  `--only id1,id2,...` (ex.: 3 páginas para 8 cortes). Dê a cada página um nome de arquivo e um `<title>` próprios ("parte 1 de 3").
- **Com várias páginas, publique uma página-índice** (um card por corte com capa, duração, nota do Gemini e o link
  "Abrir parte N"), e entregue ao usuário só esse link:
  ```bash
  python3 .claude/skills/cortes-reels/scripts/index_page.py clips.json cortes/ paginas.json --out indice/ \
    --title "Cortes · Homilia X" --subtitle "..." --review gem/revisao/
  ```
  `paginas.json` = `{"1": {"url": "https://claude.ai/artifact/...", "clips": ["01-..."]}, ...}` (anote ao publicar).
- **Limite diário: 200 arquivos enviados por dia** (todas as páginas somadas; zera à meia-noite UTC). Dez cortes de 1:30
  dão umas 87 partes. Se o limite estourar no meio, publique o resto depois da meia-noite UTC e avise o usuário qual corte
  ainda não está completo. Prefira enviar cortes inteiros primeiro, para não deixar vários pela metade.

- `*_legenda.txt` e `*.srt` → são pequenos: envie pelo chat (`SendUserFile`) ou suba para o Drive (pasta `cortes-aprovados`). Se o vídeo original for de outra conta, a pasta dele pode não ser gravável: pergunte onde criar.
- Se a música de fundo for desejada, adicione depois no próprio Instagram (evita problemas de direitos autorais).
- Nunca faça commit dos vídeos no repositório (limite de 100 MB do GitHub); só scripts e `clips.json`.
