# F6 — Playbook de continuidade e finalização no Windows 11

Quando ler: ao assumir a continuação da F6 (D-126) no Windows 11 nativo, antes de escrever qualquer código ou build.
Tamanho-alvo: 8 KB. CPs: CP4, CP5, CP6, CP7, CP8, CP12, CP13, CP14, CP15, CP16.

## 1. Estado atual ao chegar no Windows [fato]
A base da v0.21.0 (base `fd741bc` a `5e16704` integrada com F5.28–F6.2 `0.17.0..0.20.0`) foi entregue e verificada no Linux e trazida à `main` do Windows:
- **Serviço local Python (`listener/service/`)**: servidor HTTP JSON + SSE em `127.0.0.1` (`python -m listener --service`),
  zero dependência Python nova, sem Qt e sem `torch`, com 13 testes em `tests/test_service_api.py`, `ruff` e `mypy`
  limpos. Subida a frio medida no Linux: ~960 ms; `/api/status`: ~40 ms.
- **Interface Web (`ui/`)**: Workspace único em React 19 + TypeScript + Tailwind v4 + Vite (build limpo em `ui/dist/`,
  106 KB JS + 7 KB CSS gzip), cobrindo Onboarding, Pré-voo, Reuniões em Split View, Revisão inline, Player dock com
  waveform e velocidade (`1×..2×`), Ações abertas, Perguntar à base com "Ver dados", Pessoas & Vozes (U-007),
  Atividade & Custos, Configurações com busca + backup (U-010), `Ctrl+K`, Ilha de gravação, Drawer ao vivo e cartões.
- **Casca Tauri v2 (`ui/src-tauri/`) e sonda (`scripts/tauri_probe.py`)**: código Rust escrito (`lib.rs`, `sidecar.rs`,
  `win32.rs`), mas **ainda não compilado com `cargo`** porque o Linux de origem não tinha Rust nem Windows 11.
- **PySide6 legado (`listener/ui/`)**: mantido intacto e funcionando até a F6 passar em todos os critérios no Windows.

## 2. Regras para a sessão no Windows
1. Leia `AGENTS.md`, `specs/01-clausulas.md`, `specs/backlog.md`, `specs/features/F6-telas-completas.md` e
   `memory/maquina.md`.
2. Use sempre `.venv\Scripts\python.exe`, `.venv\Scripts\ruff.exe` e `.venv\Scripts\mypy.exe`. No PowerShell 5.1, use
   `git commit -F <arquivo>` (UTF-8 sem BOM) para mensagens de commit.
3. Nunca remova `listener/ui/` nem gere `.exe`/instalador final sem o OK explícito do dono (CP13).
4. Feche cada lote com testes, `ruff`, `mypy`, `npm run build`, `cargo check` e commit em PT-BR (CP16).

## 3. Lote W0 — Ambiente, compilação Tauri v2 e Sonda Go/No-Go
Antes de ligar features novas, valide a casca nativa e os overlays no Windows 11 real.

### 3.1 Conferir ferramentas e subir o serviço
```powershell
.venv\Scripts\python.exe -c "import sys, platform; print(sys.platform, platform.release())"
node -v; npm -v; rustc -V; cargo -V
.venv\Scripts\python.exe scripts\tauri_probe.py
```
- Se `cargo`/`rustc` não estiverem instalados, oriente o dono a instalar o `rustup` (sem exigir admin, se possível) ou
  use primeiro o modo navegador (`.venv\Scripts\python.exe -m listener --service --open-browser`) para validar o
  Workspace imediatamente.
- Em `ui\src-tauri\src\sidecar.rs`, o sidecar usa a env `LISTENER_PYTHON` (padrão `"python"`). No Windows em dev,
  rode com `$env:LISTENER_PYTHON = "$PWD\.venv\Scripts\python.exe"` e ajuste o `sidecar.rs` para detectar
  automaticamente `.venv\Scripts\python.exe` (dev) e `listener-meet.exe` ao lado do binário (build congelado).

### 3.2 Primeira compilação da casca Tauri v2
```powershell
cd ui
npm install
npm run build
npx @tauri-apps/cli dev
```
Ajustes esperados na primeira compilação no Windows (corrija e commite como Lote W0):
- **Ícones da aplicação e da bandeja**: adicionar `ui/src-tauri/icons/` (gerados da marca `listener/ui/icons/brand.svg`
  nos estados ocioso, gravando, pausado e salvando) e referenciar no `tauri.conf.json` e no `TrayIconBuilder`.
- **Assinaturas `windows-sys` 0.59 / Tauri 2**: conferir cast de `win.hwnd()` em `ui/src-tauri/src/lib.rs` e
  `ui/src-tauri/src/win32.rs` (`DwmSetWindowAttribute`, `SetWindowDisplayAffinity`, `SetWindowLongPtrW`, `SetWindowPos`).
- **Instância única e Jump List**: integrar instância única (mutex/pipe, F5.13) e atalhos da barra de tarefas.

### 3.3 Critérios objetivos de Go / No-Go (D-126)
Meça no Windows 11 alvo (e registre os números em `specs/decisoes.md`):

| Critério | Meta | Como medir |
| --- | --- | --- |
| Abertura a frio do Workspace | ≤ 2,0 s | Mediana de 5 aberturas até `/api/status` + primeira pintura |
| Memória parada (Workspace + serviço) | ≤ 220 MB | Working set combinado (casca Tauri + WebView2 + Python) |
| Efeito Mica e DPI | Sem corte em 100 % e 150 % | Conferir em 4K 150 % e notebook 150 % (Claro e Escuro) |
| Exclusão de captura (CP4 / U-145) | 100 % invisível no Teams | Compartilhar tela no Teams com `island`, `drawer` e `toast` abertos |
| Clique sem foco (`WS_EX_NOACTIVATE`) | Foco fica no Teams | Clicar em Pausar, Marcador, Legendas e Sugerir durante a chamada |
| CPU adicional dos overlays gravando | ≤ 3 % de 1 núcleo | Gravar 2 min com `--live` e `--screen` ativos, comparar com/sem overlays |

**Decisão obrigatória ao fim do W0:**
- **GO**: todos os critérios passam → segue 100 % Tauri v2 (Workspace + Overlays).
- **MODO HÍBRIDO**: se os overlays WebView2 passarem de 3 % de CPU ou falharem em `WDA_EXCLUDEFROMCAPTURE` /
  `WS_EX_NOACTIVATE` → mantém o **Workspace em Tauri v2** e mantém os **overlays de gravação nativos leves**
  (reaproveitando `RecordingWidget` / `CaptionTray` / `ToastManager` controlados pelo serviço), registrando a decisão
  em `specs/decisoes.md` antes de seguir.

## 4. Lote W1 — Paridade completa do `listener/service/` com o core do app
Hoje `listener/service/runtime.py` já cobre gravação de áudio L/R, reuniões, revisão, busca, ações, chat, pessoas,
fila, custos, configurações e backup, mas **ainda faltam ligar os subsistemas abaixo** (hoje presentes em
`listener/ui/controller.py`) para atingir 100 % de paridade sem o PySide6:

1. **Filho da legenda ao vivo (`--live`) + Resumo parcial (`partial_task`)**:
   - No `ServiceRuntime.start_recording()`, lançar `LiveClient` (`listener/live/client.py`), ligar `rec.set_live_tap()`,
     publicar cada legenda e mudança de estado no `EventBus` (`live.caption`, `live.state`), e rodar o agendador do
     resumo parcial (`live.summary_interval_min`, teto de orçamento partilhado).
   - Parar/cancelar encerrando o filho com os mesmos prazos (`LIVE_CLOSE_GRACE_S`, `LIVE_EOF_GRACE_S`).
2. **Sugestões ao vivo + tela nas sugestões (F5.20 / F5.21)**:
   - Adicionar rotas `POST /api/recording/suggest`, `POST /api/recording/suggest/rate`, `POST /api/recording/suggest/cancel`
     e `POST /api/recording/partial` chamando `listener/llm/suggest_task.py` e `Platform.grab_screen` / `meeting_window`
     (sem vazar conteúdo em log, D-053).
   - Ligar os botões e avaliações ("Boa", "Ruim" com motivos, "Usei", "Objetivo…", chips) no `LiveDrawerOverlay.tsx`.
3. **Gravação contínua da tela (`--screen`, F5.27)**:
   - Lançar e encerrar o filho `--screen` (`listener/screen_rec/client.py`) no `ServiceRuntime` quando `screen_monitor`
     vier preenchido no Pré-voo; expor troca/parada de monitor durante a gravação (`POST /api/recording/screen`) e
     prévia de monitores no Pré-voo (`GET /api/devices/monitor-preview/{key}`).
4. **Atalhos globais (`RegisterHotKey`), mudo do sistema e aviso de reunião sem gravação (F5.7)**:
   - Registrar `hotkeys.*` no `ServiceRuntime` (sem depender de QThread), monitorar mudo do microfone no Windows e
     portar a lógica pura de `ui/call_rules.py` para emitir `call.detected` via SSE (abrindo `call-prompt` ou aviso na
     bandeja).
   - Troca de dispositivos durante a gravação (`POST /api/recording/devices`, U-049/U-050) e detecção de eco no teste
     de 3 s do Pré-voo (`capture/align.py`, U-016).
5. **Exportação de mídia (MP3/FLAC/WAV/MP4 com guarda de revisão F5.19/F5.26/F5.27) e `.docx` (U-011)**:
   - Adicionar formatos `docx`, `audio` (MP3/FLAC/WAV) e `video` (MP4 com legenda e bloqueio quando há voz pendente) em
     `listener/service/meetings_api.py`, publicando progresso via SSE (`export.progress`) e expondo no menu Exportar de
     `MeetingDetailView.tsx`.
6. **Teste do token Hugging Face (`--hf-check`), downloads de modelos (`--live --prepare`) e gravador de atalhos**:
   - Expor `POST /api/providers/huggingface/test` e `POST /api/models/prepare` (stream de progresso via SSE) para a
     `SettingsPage.tsx`; transformar os campos `hotkeys.*` em capturador visual de teclas (CP8).
7. **Recursos de F6.1 e F6.2 já presentes no core**:
   - Expor no `listener/service/` e no Workspace o briefing pré-reunião (`U-192`), Micro-RAG/dossiê vivo ao vivo,
     reconciliação de ações abertas (`U-193`) e `minutes.memo`/termos corrigidos para promoção ao glossário (`U-195`).

## 5. Lote W2 — Ciclo automático de overlays e acabamento de UX
1. **Abertura automática de overlays**: ao receber `recording.state` com `active: true`, a casca Tauri abre a janela
   `island` (e `drawer` se `live.caption_tray` ativo), reposiciona sem sair dos monitores reais e fecha ao encerrar,
   exibindo o cartão pós-gravação não bloqueante (U-204) com "Gerar ata quando todos tiverem nome" / "Só transcrever" /
   "Abrir".
2. **Atalhos de teclado na revisão inline (`InlineReviewPanel.tsx`)**: ligar `Enter`, `Espaço` (ouvir 5 s), `↑/↓`,
   `L`, `O`, `N`, `M`, `I`, `E` quando o painel de revisão estiver aberto e o foco fora de campos de texto.
3. **Atalhos do player (`MeetingDetailView.tsx`)**: ligar `Espaço`, `←` (-10 s) e `→` (+10 s) quando o foco não estiver
   em input/textarea.
4. **Glossário automático no Pré-voo**: adicionar `POST /api/recording/glossary` (debounce de 1,5 s ao editar título ou
   participantes, chamando `listener/llm/glossary_task.py`).
5. **Perfis de voz — criar de trecho livre (`embed_range`) e separar perfil**: completar os dois últimos itens da F6
   em `PeoplePage.tsx` e `MeetingDetailView.tsx`.

## 6. Lote W3 — Verificação final, empacotamento e aposentadoria do legado
1. Rodar no Windows 11 (fora de gravação real):
   ```powershell
   .venv\Scripts\python.exe -m pytest -q --tudo -n 4 --dist loadgroup > saida.txt 2>&1
   .venv\Scripts\ruff.exe check .
   .venv\Scripts\mypy.exe
   .venv\Scripts\mypy.exe --platform linux
   cd ui && npm run build && cd src-tauri && cargo test
   ```
2. **Gate G6 (uso real)**: 1 semana de uso diário pelo dono sem terminal (Teams/Meet/Zoom, revisão, busca, ata,
   exportação, troca de tema, backup e configurações em uso).
3. **Empacotamento e limpeza (só após OK explícito do dono, CP13)**:
   - Integrar o build Tauri (`npx @tauri-apps/cli build`) com o sidecar PyInstaller em pasta (`scripts/build_exe.py`).
   - Só depois de confirmado no uso real: remover `listener/ui/` legado, `PySide6` do `pyproject.toml`, limpar os testes
     de `qtbot` obsoletos, condensar `specs/features/F6-telas-completas.md` e atualizar `specs/backlog.md`,
     `ARCHITECTURE.md` e `CHANGELOG.md`.
