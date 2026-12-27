# ARCHITECTURE.md — listener-meet

Quando ler: ao mexer em produto ou arquitetura. Cláusulas: `specs/01-clausulas.md`. Decisões: `specs/decisoes.md`.
Tabelas: `specs/dados.md`. Camada de LLM: `specs/llm-contrato.md`. Tamanho-alvo: 12 KB.

## Visão geral
App desktop, pessoal e local (Windows primeiro; Linux e macOS depois, CP15). Ele grava dois canais de áudio de
qualquer reunião, identifica quem fala por perfil de voz (pyannote), transcreve (faster-whisper), gera resumo e
ata com uma LLM trocável e guarda tudo em SQLite, para busca e perguntas. Tudo roda em CPU (CP14).

Princípios de produto:
- Funciona sozinho, no computador do usuário, sem depender de admin, de TI ou de recursos das plataformas de reunião.
- As bibliotecas locais (pyannote e Whisper) fazem o trabalho pesado; a LLM é o cérebro de contexto.
- Tudo é configurável pela interface, a qualquer momento.
- A experiência vem primeiro: toda melhoria de UX aprovada sai pronta de fábrica.

## Camadas
| Camada | Pacote | Responsabilidade |
| --- | --- | --- |
| Plataforma | `listener/platform/` | Tudo o que depende do sistema, atrás de `base.py`: dispositivos, apps tocando, microfone, loopback de app e de sistema, mudo, atalhos, processos, pastas, instância única, captura da tela. `win32/` usa sounddevice (WASAPI), proc-tap, PyAudioWPatch, pycaw, `RegisterHotKey`, Toolhelp32 e ctypes; `common/` tem as pastas e o pynput. Fora daqui não há pycaw, PyAudioWPatch, `ctypes.windll` nem `C:\`. |
| Captura | `listener/capture/` | Dois canais num relógio único (`perf_counter`): L é o microfone a 16 kHz; R é o loopback do app (a árvore de processos) ou do sistema. Mudo e pausa gravam silêncio; buracos são preenchidos pelo timestamp; pedaços FLAC de ~60 s vão para o SQLite por uma thread de trabalho. Os canais se reabrem sozinhos quando um aparelho cai (F5.9). |
| Transcrição | `listener/pipeline/` | `JobRunner` em janelas de 600 s cortadas no silêncio; faster-whisper large-v3-turbo int8 com `word_timestamps` (D-028); glossário e contexto no `initial_prompt`; idioma escolhido por reunião, sem detecção (D-060); um artefato por janela, para retomar. |
| Identificação | `listener/pipeline/` | L é o usuário (salvo no preset de sala). No R, o pyannote community-1 diariza em janelas de até 20 min, costuradas; cada voz é comparada por cosseno com as referências de voz de cada pessoa (limiar 0,60, margem 0,05; D-008, F5.15); a revisão reforça o perfil a cada confirmação. Sem o token do Hugging Face, o job só transcreve (F5.16). |
| Tela gravada | `listener/screen_rec/` | F5.27, sem `torch`: o laço da gravação (`ScreenRecorder`, 1 a 5 quadros por segundo no relógio da sessão), os pedaços de 60 s em MP4 com H.264 de CPU (`SegmentEncoder`, o PyAV só dentro das funções), o filho `--screen` e o protocolo com o serviço (`client.py`, controlado por `listener/service/screen_controller.py`), e o bloco do `--check`. |
| Inteligência | `listener/llm/`, `pipeline/llm_{steps,context,tasks}.py` | Contrato único de provedor (texto, JSON validado pelo projeto, áudio, imagem, embeddings, streaming) com adaptadores Gemini, OpenAI e Claude carregados sob demanda, e um provedor local de embeddings (e5-small em ONNX, preparado via `--prepare-rag`). Prompts, esquemas, validação de evidência e render da ata são do projeto. Tarefas: glossário, identidade por contexto, ata, resumo executivo, pré-resumo, título, transcrição revisada, memorando da ata e chats. |
| Base | `listener/store/` | `listener.db`, um `listener-audio-AAAA-MM.db` e um `listener-screen-AAAA-MM.db` (F5.27) por mês, anexados sob demanda na mesma fila de até 8 por conexão (D-003, D-039), em WAL. Conexão por thread, migrações atômicas, `Store` como fachada dos repositórios com os papéis APP, WORKER e READONLY, fila de jobs com claim atômico e artefatos no banco. |
| Busca | `listener/rag/` | Trechos de 60 a 120 s e itens da ata com nome e cargo; FTS5 obrigatório; vetores float32 com modelo e dimensão por vetor (D-009); busca por assinatura binária em numpy, sem sqlite-vec (D-048); híbrida por RRF com teto por reunião; chat com citações; "perguntar à base" numa sandbox SQL somente leitura (F5.10). |
| Serviço local | `listener/service/` | F6 (D-126) e F6.3 (D-128): servidor HTTP JSON + SSE único em `127.0.0.1` com token efêmero por sessão (`python -m listener --service`), stdlib pura (sem `torch`), `TCP_NODELAY` e fechamento da conexão SQLite por conexão TCP, expondo captura, reuniões, revisão inline, busca híbrida, ações, perguntar à base, pessoas/vozes, fila, custos, armazenamento/backup, configurações totais (CP8), `/api/meetings/{id}/audio` em fluxo (`StreamBody` com `Range`/`If-Range`/ETag e cache LRU de janelas/waveform só em memória, CP9) e parada graciosa (`POST /api/app/shutdown`, CP3). |
| Interface | `ui/`, `ui/src-tauri/` | F6 (D-126, D-155, D-157) e F6.3 (D-128): Workspace único em React + TypeScript + Tailwind + Vite hospedado em Tauri v2 (WebView2, Mica real na janela principal + barra de título no tema, bandeja, parada graciosa via `POST /api/app/shutdown` e overlays em bundle próprio `overlay.html` com `WDA_EXCLUDEFROMCAPTURE` + `WS_EX_NOACTIVATE`: Ilha de gravação e cartões discretos `toast`/`call-prompt` destruídos ao ocultar); SSE único entre janelas via Web Locks + `BroadcastChannel` (`listener-events`), com fallback por visibilidade. Empacotamento `--onedir`: `listener-meet.exe` (Tauri v2) + `listener-meet-core.exe` (sidecar PyInstaller). |
| Config | `listener/config/` | Padrões e tipos das configurações (`SPECS`) e o ponteiro da pasta do banco (D-029). |
| Log | `listener/log.py` | stderr sempre; arquivo rotativo escolhido pelo usuário, com nível configurável (D-033). |

## Fluxo de uma reunião
1. **Antes de gravar.** Microfone, fonte (um app tocando ou o sistema), medidores e teste; título, participantes e
   objetivo opcionais; a LLM monta o glossário.
2. **Gravação.** Ilha flutuante com tempo, medidores, saúde dos canais, pausar, marcador com nota, mudo global
   (D-004), gravação opcional da tela (F5.27), parar e cancelar. O Pré-voo vincula o assunto do Teams ao
   início agendado pela F6.30. A F6.20 separa o progresso do áudio processado e salvo. A falha fatal do
   consumidor de áudio chega pelo estado e pelo evento de parada. A D-176 confere o isolamento de cada
   processo no adaptador antes de somar o áudio ao canal R.
3. **Processamento.** Começa sozinho ao parar (D-014), num subprocesso: diarização e identificação do R, Whisper em L
   e R. Acima do limiar, o nome é direto; abaixo, a LLM propõe por contexto; sem pista, a voz fica sem nome.
4. **Revisão.** O usuário confirma as vozes de baixa confiança ouvindo um trecho; cada confirmação reforça o perfil.
   O banco guarda a versão da LLM e a editada.
5. **Depois.** Ata, ações e resumo a pedido (D-063); Histórico, busca e chat com citações [mm:ss] que tocam o áudio.

## Processos
| Processo | Comando | Prioridade | Papel |
| --- | --- | --- | --- |
| Casca Tauri | `listener-meet.exe` (`ui/src-tauri/`) | normal | Janela principal do Workspace, overlays WebView2, bandeja, instância única e vigia do serviço (`sidecar_watch.rs`). |
| Serviço local | `python -m listener --service` (`listener-meet-core.exe`) | normal | Core HTTP JSON + SSE em `127.0.0.1` com token por sessão; captura, aparelhos na thread principal (`DeviceQueue`), áudio em fluxo, chats, exportações e recuperação de queda. Nunca importa `torch`. |
| Worker pesado | `--worker` | abaixo do normal; ociosa durante uma gravação | Diarização, identificação e transcrição, um job por vez. Dentro do job, com `pipeline.parallel_streams > 1` (F6.31; padrão 1, em série: D-187), vozes (diarizar, casar, vetor do usuário), Whisper do R e Whisper do L correm em faixas paralelas (`pipeline/lanes.py`) que dividem `pipeline.torch_threads`; os segmentos esperam as três. Solto do app (`Platform.spawn_detached`): termina a fila mesmo com o app fechado e sai após 60 s ocioso. |
| Worker leve | `--worker --light` | abaixo do normal | Jobs `llm` e `index`, sem `torch`. Pode rodar durante a gravação. Fica até 10 min ocioso. |
| Tela | `--screen` | abaixo do normal (rebaixa-se ao nascer) | F5.27: grava o monitor escolhido. Filho do app (`Platform.spawn_child`, pipes binários, sem janela), preso à tela da gravação: linhas JSON nos dois sentidos, e o fim do stdin fecha o último pedaço e o encerra. Papel WORKER: anexa só o arquivo da tela, em escrita, sem criar. |
| Preparo local | `--prepare-rag` | abaixo do normal | F5.1 (D-157): baixa o modelo `e5-small` (ONNX) da busca local em filho isolado com progresso em linhas JSON. |

Regras dos processos:
- **Fila.** O serviço cria o job ao parar e lança o worker (conferindo `Platform.is_pid_alive` antes do cooldown). O
  worker faz o claim atômico (`embed_range` na faixa rápida do pesado), bate o heartbeat numa thread própria com vigia
  de progresso de `300 s` no pesado (F6.19) e grava um artefato por janela. O Workspace recebe o andamento da fila por
  SSE (`QueueWatcher`, `queue.progress`, `queue.changed` e `voices_ready` pós-`match`).
- **Lease da gravação.** Na gravação, o worker pesado passa à prioridade ociosa. A pausa é opcional (D-164).
  Ele confere a lease, a pausa manual e o
  cancelamento dentro da janela (`in_window_checkpoint`, chamado pelo gancho do pyannote a cada lote, pelo gerador do
  Whisper a cada segmento e em fatias cooperativas pelo transcritor de áudio via LLM) e cai para a classe ociosa
  enquanto a lease vale (F5.18, F6.19). Com faixas (F6.31), durante a lease só a primeira faixa viva (V, R, L) calcula e
  as outras esperam sem marcar pausa; a pausa manual e `pause_on_record` param todas; falha ou cancelamento numa faixa
  param as irmãs no gancho seguinte, e a coluna `step` só mostra a transcrição depois dos clusters gravados.
- **Worker leve.** Em modo contínuo (`light_pool.py`, F6.19), despacha em paralelo jobs `llm` de reuniões distintas
  (`distinct_meeting=True`, serializando a mesma reunião) sob um `BoundedSemaphore(llm.max_parallel)` global do
  processo, ao lado de `1` slot independente para `index`. No `LlmJobRunner`, `IDENTIFY` corre em paralelo a
  `REVISE -> MINUTES -> (EXECUTIVE, PRE_SUMMARY, TITLE)` num `asyncio.run()` com `TaskGroup`. O cliente de rede nasce e
  morre dentro do laço; nunca há `await` dentro de transação. Um vigia derruba o worker se o laço ficar parado por
  `120 s` (D-058). O `index` pede vetores fora de transação, os adia durante gravação e cede CPU entre lotes no `e5-small`
  local quando há `llm` ativo.
- **Tela.** O serviço cria o arquivo da tela do mês e lança o filho com o `t0_perf` da sessão. O filho pede os pixels
  físicos antes de ler os monitores, roda o laço numa thread e grava os pedaços em ordem noutra (`screen-write`), com
  nova tentativa em "database is locked". A parada da reunião espera o filho sair (até 10 s) antes de a reunião entrar
  na fila; a primeira queda relança, a segunda para só a tela.
- **Eco.** Fora do preset de sala, os blocos do L que são eco do R são zerados para o Whisper e para o reforço do
  perfil (`pipeline/echo_gate.py`); a regra é a de `capture/echo.py`.
- **Instância única.** A casca Tauri usa plugin de instância única (`single-instance`) e o serviço pega um mutex da
  plataforma por pasta de banco (`listener-meet-svc-<hash>`, código 75 se ocupada; F6.5).

## Threads e tarefas no serviço
- A thread principal do `--service` roda a `DeviceQueue` (operações de áudio/COM/PortAudio/Core Audio e `keep_awake`,
  acordando a cada <= 200 ms, F6.6); o `ThreadingHTTPServer` atende na thread `service-http` e fecha a conexão SQLite
  ao fim de cada conexão TCP (F6.3).
- Os callbacks de áudio só enfileiram blocos imutáveis. Uma thread de trabalho, não daemon, faz mono, reamostragem
  com estado, pedaços, FLAC e gravação com retentativa, e publica snapshots por SSE para o Workspace e os overlays.
- Uma conexão SQLite por thread.
- Trabalho longo roda em threads próprias de controle no serviço (sem bloquear a `DeviceQueue`): busca (com cache das
  assinaturas do modelo ativo), chats, glossário, exportação de .docx/áudio/vídeo com progresso SSE (`ExportController`,
  Pillow em `listener/media/pil_frames.py`, uma por vez, aguardando parada durante gravação), preparo do `e5-small`
  (`ModelsController`), atalhos globais, vigia de chamadas e vigia de aparelhos (`device_liveness.py`, 1 s).
- A exportação tem prioridade normal: uma thread de prioridade baixa segurando o GIL atrasaria a captura e o servidor
  HTTP.
- A reprodução de áudio no Workspace usa `<audio>` sobre `GET /api/meetings/{id}/audio` (`StreamBody` em fluxo com
  `Range`/`If-Range`/ETag e cache LRU de janelas/waveform em memória, F6.3).
- O embedder local é uma sessão ONNX por processo, sob lock, que calcula na thread de quem chama e é solta após 10 min
  de ociosidade.
- Na saída (`POST /api/app/shutdown` ou sinal do SO), o serviço encerra gravação/filhos e espera as tarefas antes de
  fechar o banco (F6.5).
- `from __future__ import annotations` fica em todo módulo até o piso do Python subir para 3.14.

## Logs
Cinco arquivos na pasta do log: `listener.log` (serviço), `listener-worker.log` (worker pesado), `listener-llm.log`
(worker leve), `listener-screen.log` (tela, F5.27) e `listener-prepare.log` (preparo do `e5-small`, D-157). A categoria
é o logger `listener.<módulo>`.
| Nível | O que registra |
| --- | --- |
| DEBUG | o detalhe de cada chamada, lote ou decisão; configuração mudada; apps com som, só quando mudam |
| INFO | marcos e ações do usuário: gravação, pausa, mudo, marcador, fonte, janelas, revisão, player, fila, worker lançado ou não e por quê, fim de cada chamada à LLM com latência e tokens, exportação |
| WARNING | o recuperável: job devolvido à fila, chamada que falhou de vez, terminal fechado com o app aberto |
| ERROR | falha: tentativas esgotadas, vigia do laço |

O faulthandler grava a queda nativa num `<log>-crash.log` ao lado de cada log, sem rotação (no mesmo arquivo, o
Windows recusava a rotação; D-072). Nunca vão para o log: nome de pessoa, fala, título de reunião ou de janela,
e-mail, chave, token ou caminho do usuário (D-053, D-056, D-092). Vão ids, contagens, durações, modelos e estados.

## Stack
Python 3.12 ou mais novo (CP17; teto `<3.14` enquanto o WhisperX e o torch o exigirem) · sounddevice ·
proc-tap · PyAudioWPatch e pycaw (só no Windows) · soundfile · scipy · faster-whisper (CTranslate2 int8) ·
pyannote.audio 4 (community-1, com o token do Hugging Face) · SQLite com FTS5 · numpy · google-genai, openai e
anthropic · onnxruntime e tokenizers (busca local) · python-docx · PyAV (exportação de vídeo; vem com o
faster-whisper) · pynput (Linux e macOS) · Tauri v2 + WebView2 (`listener-meet.exe`) e PyInstaller `--onedir` para o sidecar (`listener-meet-core.exe`, D-069, D-126). As versões travadas estão em `requirements/windows.txt`.

## Riscos de desenho
- Fala sobreposta no canal R reduz a precisão da diarização.
- A CPU é dividida com o app de reunião: por isso o pesado cede durante a gravação.
- O banco cresce de 5 a 6 GB por mês a 16 kHz (D-015); o app mostra o tamanho por arquivo e oferece backup online
  (U-010, U-205).
- Codecs diferentes por plataforma deslocam os embeddings de voz: as referências por pessoa atenuam (F5.15).
- As chaves ficam em texto aberto no banco (CP10): a pasta do banco fora do git e de pasta sincronizada.
