# F6 — Roteiro de continuidade da finalização no Windows 11

Quando ler: ao retomar a F6 (`D-126`, `D-127`) para fechar o Gate G6 ou executar a limpeza final pós-PySide6.
Tamanho-alvo: 5 KB. CPs: CP4, CP8, CP12, CP13, CP14, CP15, CP16.

## 1. Marcos concluídos na F6 (`0.21.0`, `[fato]`)
As medições numéricas de referência moram em `specs/decisoes.md`; o estado vivo fica em `specs/backlog.md`.

| Etapa | O que foi entregue e verificado |
| --- | --- |
| **Lote W0 — Casca Tauri v2 e Go/No-Go** | Compilação Rust/MSVC no Windows 11 (`ui/src-tauri/` com `--features custom-protocol`), ícones de app e bandeja, instância única, Mica, descoberta de `.venv\Scripts\python.exe` e executável ao lado em `sidecar.rs`, correções de CPU/transparência dos overlays e **GO 100 % Tauri v2** (`<= 2,0 s`, `<= 220 MB`, `<= 3,0 %` CPU, `WDA_EXCLUDEFROMCAPTURE` + `WS_EX_NOACTIVATE` + `WS_EX_TOOLWINDOW`, `D-127`). |
| **Lote W1 — Paridade do serviço local (`W1.1`–`W1.5`)** | `listener/service/` ligado em `--live` + resumo parcial (`W1.1`), sugestões ao vivo com captura de tela (`W1.1`), `--screen` + prévia de monitores + troca de dispositivos + teste de eco (`W1.2`), atalhos globais + mudo do sistema + sensor de chamadas (`W1.3`), exportações `.docx`/áudio/vídeo com progresso SSE + `--hf-check` + `--live --prepare` + capturador de atalhos (`W1.4`), e briefing pré-reunião / reconciliação de ações / aprendizado da ata F6.1–F6.2 (`W1.5`). |
| **Lote W2 — Overlays e UX (`W2.1`–`W2.2`)** | Ciclo automático de overlays `island`/`drawer` + cartão pós-gravação `U-204` + atalhos de revisão inline e player (`W2.1`), glossário automático no Pré-voo + criação de perfil por trecho livre (`embed_range`) + separação de perfil (`W2.2`), correções pós-teste da fila de vozes (`--worker --db`, `QueueWatcher`, `POST /api/queue/kick`, retomada pós-`AppState.IDLE`), fundo `transparent` no `html`, `.shadow(false)` e `resize_overlay` via `ResizeObserver`. |
| **Lote W3 — Empacotamento integrado** | `scripts/build_tauri.py` + `scripts/build_exe.py --zip` gerando `build/exe/dist/listener-meet/` com `listener-meet.exe` (Tauri v2) + `listener-meet-core.exe` (PyInstaller `--onedir --windowed`) + `listener-meet-0.21.0-win64.zip`, rotação de `logs/listener.log` em `listener/service/server.py`, validação com `--probe` e subida empacotada isolada sem `.venv`. |

## 2. Regras e ferramentas no Windows 11
- Leia `AGENTS.md`, `specs/01-clausulas.md`, `specs/backlog.md` e `memory/maquina.md`.
- Use `.venv\Scripts\python.exe`, `.venv\Scripts\ruff.exe` e `.venv\Scripts\mypy.exe`; para `cargo` sem Developer Prompt, `scripts/build_tauri.py` injeta `~/.cargo/bin` e `Visual Studio\...\SDK\ScopeCppSDK\vc15`.
- No PowerShell 5.1, encadeie comandos com `;` + `$LASTEXITCODE` e faça commits via `git commit -F <arquivo>` (UTF-8 sem BOM).
- Nunca remova `listener/ui/` nem gere novo instalador/`--zip` de distribuição sem o OK explícito do dono (`CP13`).

## 3. Como retomar nas próximas sessões (restante do Lote W3)
1. **Confirmar Gate G6 (uso real)**: validar o pacote `build/exe/dist/listener-meet/listener-meet.exe` no dia a dia (~1 semana em Teams/Meet/Zoom sem terminal, fila de vozes, revisão, busca, ata/exportação, troca de tema, backup e configurações).
2. **Melhorias opcionais apontadas nas dívidas técnicas (`specs/backlog.md`)**:
   - Ligar os filtros de **Pessoa** e **Período** em `ui/src/pages/MeetingsPage.tsx` também na listagem sem texto de busca (`/api/meetings`).
   - Adicionar `watcher.tick()` após o `break` em `tests/test_service_queue_worker.py::test_end_to_end_real_worker_subprocess_processes_voices`.
3. **Limpeza final do PySide6 (somente após OK explícito do dono, `CP13`)**:
   - Remover `listener/ui/` e o fallback `from .ui.app import run` em `listener/__main__.py` (manter `--selftest`, `--check`, `--downgrade`, `--worker`, `--live`, `--screen`, `--hf-check` e `--service`, além de avaliar o comportamento de execução padrão sem args ou com erro amigável apontando para a casca Tauri).
   - Remover `"PySide6"` de `pyproject.toml`, `requirements/windows.txt`, `listener/about.py` (`CREDITS`), `listener/log.py` (`log_versions`) e `METADATA` em `scripts/build_exe.py`.
   - Em `scripts/build_exe.py`, substituir `ICON_PROBE` Qt por `ui/src-tauri/icons/icon.ico` e retirar `listener.ui.icons` de `DATA_PACKAGES`; em `scripts/exe_probe.py`, remover o bloco `qt()` e sua exigência em `verdict()`.
   - Auditar os `121` arquivos de teste em `tests/` e os `17` scripts em `scripts/` que citam `listener.ui`, `PySide6`, `qtbot` ou `qapp`: remover os obsoletos de UI Qt e preservar testes de regra pura de negócio/core que apenas compartilhavam arquivo ou fixtures.
   - Rodar verificação completa (`.venv\Scripts\python.exe -m pytest -q --tudo -n 4 --dist loadgroup > saida.txt 2>&1`, `ruff check .`, `mypy`, `mypy --platform linux`, `cd ui && npm run build`, `cargo test`), atualizar `ARCHITECTURE.md`, `CHANGELOG.md`, `specs/backlog.md` e `specs/features/F6-telas-completas.md`, regerar `scripts/build_exe.py --zip`, validar `--probe` + subida isolada, commitar e subir após aprovação.
