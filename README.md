# listener-meet

Gravador de reuniões desktop para Windows, de código aberto (MIT), construído em **Python 3.12 + SQLite** no core e
**Tauri v2 + React** no Workspace. Grava Teams, Meet, Zoom ou qualquer app sem bot na chamada e sem ligar nada na
plataforma. Identifica quem fala por perfil de voz, transcreve na sua própria máquina (só CPU, sem GPU), captura a tela
opcionalmente e gera atas com evidência usando a LLM que você escolher (**Gemini**, **Claude** ou **GPT**). Tudo fica
num banco SQLite local no seu computador.

![Workspace do listener-meet v0.33: ata por modelo técnico com citações clicáveis, série vinculada, opção Incluir telas, ações, transcrição por falante e player com forma de onda](docs/tela-ata.png)

## Título e horário das reuniões do Teams

Ao abrir o Pré-voo pelo aviso de chamada ou selecionar o Teams, o app sugere o assunto da janela. Com uma agenda
configurada em **Configurações → Integrações** (Microsoft 365, link .ics ou JSON local), ele procura o compromisso
correspondente e acrescenta o início marcado no fuso local. Por exemplo, **Planejamento — 26/12/2026 14:30**,
mesmo se você começar a gravar às 14:37. Sem correspondência segura, fica só o assunto da janela. Você pode
escolher outro compromisso em **Agenda de hoje** ou editar o título antes de gravar.

## Recursos do Workspace

- **Workspace moderno (Tauri v2 + React):** temas claro e escuro, Split View redimensionável, paleta de comandos
  (`Ctrl+K`), revisão de vozes inline, abertura de reuniões em janela avulsa e ilha flutuante fora da captura de tela.
- **Reprodução da tela gravada e capítulos visuais:** assista à tela sincronizada ao áudio na aba **Tela** (com **Tela
  cheia**), navegue por capítulos automáticos de troca de slide extraídos em CPU pura e inclua opcionalmente até 8
  quadros-chave na geração da ata (**Incluir telas**).
- **Recorte de trecho e print rápido para compartilhar:** copie o print exato da tela em 1 clique na aba **Tela**
  (**Copiar print**) ou abra **Compartilhar / recortar trecho…** na transcrição para copiar o trecho citado com
  timestamps, copiar o print, ouvir a prévia ou exportar recortes **MP3** e **MP4** de até 10 minutos.
- **Modelos de ata por tipo de reunião:** cinco modelos embutidos e editáveis (*Padrão*, *1:1*, *Alinhamento técnico*,
  *Cliente / Comercial* e *Entrevista*) no Pré-voo, na aba *Resumo & Ata* e em *Configurações -> Prompts*.
- **Séries e projetos recorrentes:** agrupe reuniões recorrentes para pré-preencher participantes, glossário histórico
  local e modelo de ata no Pré-voo, e filtre *Reuniões*, *Ações* e *Perguntar à base* por série.
- **Re-identificação retroativa e saúde de vozes:** reaplique perfis confirmados em reuniões antigas sem re-rodar o
  pyannote, confirme sugestões em lote e detecte amostras de voz suspeitas com invalidação não-destrutiva.
- **Áudio resiliente e troca de fone sem corte:** reconexão automática se o microfone ou fone desconectar durante a
  gravação e seleção de saída de áudio direto no player.

## Tour pela interface

### Reprodução da tela e capítulos visuais

A aba **Tela** sincroniza o vídeo gravado (`libx264` em CPU pura) com o player e a transcrição, extrai miniaturas nos
momentos de troca de slide e traz o botão **Copiar print** direto no cabeçalho:

![Aba Tela do listener-meet com reprodutor sincronizado, botão Copiar print, Tela cheia e faixa horizontal de capítulos visuais clicáveis](docs/tela-capitulos.png)

### Compartilhar e recortar trecho

Pelo menu de contexto ou ao passar o mouse sobre qualquer fala da transcrição, o modal **Compartilhar trecho** permite
ajustar início e fim, ouvir a prévia, copiar o texto formatado com citação, copiar o print da tela ou baixar um recorte
**MP3** ou **MP4**:

![Modal Compartilhar trecho exibindo citação formatada, print da tela no instante do trecho e botões para ouvir, copiar texto, copiar print e exportar MP3 ou MP4](docs/tela-recorte.png)

### Perguntar à base e Séries (modo escuro)

Combine consultas SQL somente leitura com busca híbrida (palavras + vetores locais) sobre todo o histórico, filtrando
por **Série** ou pessoa, com links diretos para o minuto exato de cada reunião e inspeção dos dados consultados (**Ver
dados**):

![Tela Perguntar à base em modo escuro filtrada por série, com resposta estruturada, chips clicáveis para o minuto exato da reunião e botão Ver dados](docs/tela-perguntar.png)

### Pessoas & Vozes — perfis, saúde de amostras e reaplicação retroativa

Cada pessoa ganha um perfil de voz que melhora a cada confirmação. O painel sinaliza automaticamente amostras
discrepantes (**amostra suspeita**) e permite reaplicar novos perfis em reuniões antigas com **Reaplicar vozes**:

![Tela Pessoas & Vozes exibindo perfis com contagem de amostras, botão Reaplicar vozes e alerta de amostra suspeita](docs/tela-pessoas.png)

## O que ele faz

- **Dois canais + tela opcional.** Seu microfone e o áudio do app da reunião são gravados separados no mesmo relógio;
  a tela do monitor escolhido pode ser gravada junto a 1 fps (~33 MB/h). Se você entra numa chamada e esquece de gravar,
  o app avisa.
- **Identificação por voz local.** Diarização com pyannote em CPU pura, revisão guiada inline com atalhos de teclado,
  re-identificação retroativa em reuniões antigas e diagnóstico de saúde das amostras.
- **Transcrição local.** Whisper (`faster-whisper` `int8`) só com CPU, sem placa de vídeo, processando na fila em
  segundo plano ao fim da reunião, com prioridade ociosa durante outra gravação e pausa opcional.
- **Atas com evidência e modelos.** Decisões, ações (com dono, prazo e reconciliação entre reuniões) e resumos por
  modelo editável. Cada item aponta o minuto exato da fala que o sustenta e pode usar quadros da tela gravada.
- **Séries e Perguntar à base.** Organize reuniões recorrentes com briefing e glossário histórico local, e faça
  perguntas em linguagem natural sobre todo o histórico com busca híbrida (FTS5 + embeddings locais) e citações
  clicáveis.
- **Exportação completa e recortes.** Exporte reuniões inteiras em `.md`, `.docx`, `.mp3` e `.mp4` (com tela e legendas
  `mov_text`), ou compartilhe trechos curtos e prints direto da interface.
- **LLM trocável.** Gemini, Claude ou GPT: trocar é configuração. Prompts, esquemas de validação e controle de custo são
  do projeto, não do provedor.

## Apoie o listener-meet

O listener-meet é gratuito, de código aberto e feito por uma pessoa só. Se ele te poupa tempo, um gesto simbólico ajuda
a manter tudo funcionando e a trazer novidades:

- **Pix:** R$ 0,99, ou o valor que você quiser, para a chave `herculanocm@outlook.com`.
- **PayPal:** US$ 0,20 para `herculanocm@outlook.com`, pelo "Enviar dinheiro" do PayPal.

O app traz o mesmo convite em **Configurações -> Armazenamento & Sobre**. Uma estrela no repositório e indicar o projeto
a quem vive em reunião também ajudam. Obrigado de verdade!

## Seus dados

- Áudio (FLAC por mês), tela gravada opcional (pedaços MP4 no SQLite), transcrições, capítulos, perfis de voz e
  configurações ficam no SQLite local, numa pasta que você escolhe.
- Se houver tela gravada e o modelo aceitar imagens, **Incluir telas** vem marcado com limite de oito quadros.
  Desmarque para gerar a ata só com texto. A escolha também vale quando gerar o resumo exige uma nova ata.
  O áudio bruto só sai se você habilitar explicitamente.
- Nada é apagado sozinho: só você apaga (inclusive é possível apagar só a tela de uma reunião mantendo áudio e ata).
- As respostas de mídia e prints do serviço local usam `Cache-Control: no-store`, e arquivos temporários de recorte são
  removidos imediatamente após a exportação.
- As chaves de API ficam no banco, em texto aberto: mantenha a pasta do banco fora do OneDrive e do git.
- Grave só com o consentimento de quem participa da reunião.

## O que você precisa

- Windows 11, onde o app é desenvolvido e testado. Linux e macOS estão no plano (`F7`).
- Python 3.12, Node.js (para compilar a interface React em `ui/`) e uma CPU comum (sem necessidade de GPU dedicada).
- O token gratuito do Hugging Face (para o pyannote identificar quem fala) e a chave da LLM (para atas e perguntas). O
  assistente da primeira abertura guia onde configurar ambos.

## Rodar (Windows)

```powershell
# venv Python 3.12 no checkout, com a stack travada do Windows (versões provadas na máquina alvo; D-050)
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements\windows.txt
.venv\Scripts\python.exe -m pip install -e . --no-deps
# compilar o Workspace React uma vez (ou usar a casca Tauri em ui/src-tauri/) e abrir pelo navegador local:
cd ui; npm install; npm run build; cd ..
.venv\Scripts\python.exe -m listener --service --open-browser
```

Sem a stack de ML (só captura, fila e LLM): `pip install -e ".[dev,win32,llm]"`; a busca local e o `.docx` pedem também
`[local,docx]` (o lock do Windows já traz os dois), e o modelo de busca local pode ser preparado em **Configurações ->
Busca & Banco**. Para atualizar o lock, o comando está no cabeçalho de `requirements/windows.txt`.

### Atalhos e utilitários

- `Ctrl+K`: paleta de comandos global (buscar reuniões, abrir telas, trocar tema, iniciar gravação).
- `Ctrl+Alt+Shift+R`: abrir Pré-voo / iniciar gravação · `Ctrl+Alt+Shift+H`: abrir Workspace/Histórico.
- `Ctrl+Alt+Shift+P` (pausar/retomar) · `Ctrl+Alt+Shift+M` (marcador com nota) · `Ctrl+Alt+Shift+U` (mudo) ·
  `Ctrl+Alt+Shift+S` (parar). Todos são editáveis em **Configurações -> Atalhos**.
- Durante a gravação, a ilha flutuante permanece fora da captura de tela e permite trocar microfone/saída sem parar.
- Diagnóstico pelo terminal: `python -m listener --selftest` (grava alguns segundos sem interface) e `python -m listener
  --check <pasta do banco>` (relatório de continuidade das gravações, tela, índice de busca e identidade).

## Gerar o executável e o zip (Windows)

O pacote integrado sai numa pasta (`--onedir`), montado por `scripts/build_exe.py` + `scripts/build_tauri.py` (`D-069`,
`D-127`, `F6.16`): a casca nativa Tauri v2 (`listener-meet.exe`, com o Workspace React/Vite embutido) e o sidecar Python
(`listener-meet-core.exe`, PyInstaller `--onedir --windowed`), sem descompactação lenta a cada abertura.

Com dois cliques em `gerar-exe.bat` na raiz (ou `gerar-exe.bat --no-zip` para desenvolvimento local), o script:

1. Roda o preflight (`scripts/build_env.py --preflight`) validando Python 3.12+, Node/npm, Rust/cargo, MSVC Build Tools
   e se o app está fechado antes de criar `.venv` ou baixar pacotes.
2. Instala os locks `requirements/windows.txt` + `requirements/build-windows.txt` (usando `uv` quando disponível, ou
   `pip --prefer-binary`) e `ui\node_modules` (`npm ci --prefer-offline`) apenas quando faltam ou mudaram.
3. Compila Vite/Tauri e PyInstaller em paralelo com cache incremental e logs separados em `build\exe\logs\`.

- Em cópia baixada pelo **ZIP do GitHub (`sem-git`)**, `gerar-exe.bat` emite um aviso e gera apenas o executável local
  (`--no-zip` automático); `python scripts\build_exe.py --zip` mantém a trava de commit para release (`D-081`).
- O app fica em `build\exe\dist\listener-meet\listener-meet.exe` (ao lado de `listener-meet-core.exe` e `_internal\`).
- Para compartilhar, use o `build\exe\listener-meet-<versão>-win64.zip` inteiro: o `.exe` sozinho não roda.
- A versão vem de `listener/__init__.py` (`0.36.0`), e o commit do build aparece em **Configurações -> Armazenamento &
  Sobre** (`D-081`).

## Como contribuir

Este repositório segue **Spec-Driven Development**: nenhum código existe sem uma spec aprovada pelo dono. Comece por
uma issue com o problema ou a ideia; a mudança vira uma spec em `specs/features/` (modelo em `specs/README.md`) e o
código vem depois da aprovação.

- Pessoas e LLMs: comecem por [AGENTS.md](AGENTS.md) (regras, comandos, mapa do código e ordem de leitura).
- Arquitetura do sistema: [ARCHITECTURE.md](ARCHITECTURE.md).
- O que não se negocia: [specs/01-clausulas.md](specs/01-clausulas.md) (cláusulas do projeto).
- Estado atual e pendências: [specs/backlog.md](specs/backlog.md).
- Histórico detalhado de versões: [CHANGELOG.md](CHANGELOG.md).

Frentes abertas para quem quiser ajudar:
- **Linux e macOS (`F7`):** tudo que depende do sistema operacional fica isolado em `listener/platform/<os>/`.
- **Tradução da interface:** hoje os textos da UI são fixos em português.
- **Testes de verdade** em outras máquinas, headsets, monitores HiDPI e apps de reunião.
- **Outros provedores** de LLM e embeddings: a camada em `listener/llm/` é agnóstica.

Verificações (qualquer sistema, com fakes `LISTENER_PIPELINE=fake` e `LISTENER_LLM=fake`):
- Testes rápidos: `python -m pytest -q` · suíte inteira: `python -m pytest -q --tudo -n 4 --dist loadgroup`.
- Lint e tipos: `ruff check .` · `mypy listener tests` · `mypy --platform linux listener tests`.
- Interface (`ui/`): `npm run typecheck` · `npm run build` · `npm run probe` (sondas de layout, contraste, budget e
  fluxos CDP). No Linux, a captura precisa da `libportaudio2`.

## Licença

O código deste repositório é MIT ([LICENSE](LICENSE)).

Atenção ao distribuir o executável: o pacote gerado leva bibliotecas de terceiros, cada uma com a própria licença. Em
especial, o FFmpeg que vem com o PyAV traz o `libx264`, que é GPL: quem redistribui o `.exe` ou o zip precisa cumprir
também essa licença.
