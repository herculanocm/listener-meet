# F6 — Roteiro de continuidade da finalização no Windows 11

Quando ler: ao retomar a F6 (`D-126`, `D-127`) para fechar o Gate G6 ou executar a limpeza final pós-PySide6.
Tamanho-alvo: 5 KB. CPs: CP4, CP8, CP12, CP13, CP14, CP15, CP16.

## 1. Marcos concluídos na F6 (`0.21.0` → `0.26.0`, `[fato]`)
As medições numéricas de referência moram em `specs/decisoes.md`; o estado vivo fica em `specs/backlog.md`.

| Etapa | O que foi entregue e verificado |
| --- | --- |
| **Lote W0 — Casca Tauri v2 e Go/No-Go** | Compilação Rust/MSVC no Windows 11 (`ui/src-tauri/` com `--features custom-protocol`), ícones de app e bandeja, instância única, Mica, descoberta de `.venv\Scripts\python.exe` e executável ao lado em `sidecar.rs`, correções de CPU/transparência dos overlays e **GO 100 % Tauri v2** (`<= 2,0 s`, `<= 220 MB`, `<= 3,0 %` CPU, `WDA_EXCLUDEFROMCAPTURE` + `WS_EX_NOACTIVATE` + `WS_EX_TOOLWINDOW`, `D-127`). |
| **Lote W1 — Paridade do serviço local (`W1.1`–`W1.5`)** | `listener/service/` ligado em `--live` + resumo parcial (`W1.1`), sugestões ao vivo com captura de tela (`W1.1`), `--screen` + prévia de monitores + troca de dispositivos + teste de eco (`W1.2`), atalhos globais + mudo do sistema + sensor de chamadas (`W1.3`), exportações `.docx`/áudio/vídeo com progresso SSE + `--hf-check` + `--live --prepare` + capturador de atalhos (`W1.4`), e briefing pré-reunião / reconciliação de ações / aprendizado da ata F6.1–F6.2 (`W1.5`). |
| **Lote W2 — Overlays e UX (`W2.1`–`W2.2`)** | Ciclo automático de overlays `island`/`drawer` + cartão pós-gravação `U-204` + atalhos de revisão inline e player (`W2.1`), glossário automático no Pré-voo + criação de perfil por trecho livre (`embed_range`) + separação de perfil (`W2.2`), correções pós-teste da fila de vozes (`--worker --db`, `QueueWatcher`, `POST /api/queue/kick`, retomada pós-`AppState.IDLE`), fundo `transparent` no `html`, `.shadow(false)` e `resize_overlay` via `ResizeObserver`. |
| **Lote W3 — Empacotamento integrado e remoção do PySide6 (`0.26.0`, `D-155`)** | `scripts/build_tauri.py` + `scripts/build_exe.py --zip` gerando `listener-meet.exe` (Tauri v2) + `listener-meet-core.exe` (PyInstaller `--onedir --windowed`); remoção completa de `listener/ui/`, `PySide6`, `shiboken6`, `pytest-qt`, 13 sondas Qt e 69 arquivos de testes Qt, preservando 100 % dos testes core (`1.515 passed` com `-p no:qt`), `build_exe.py` usando `ui/src-tauri/icons/icon.ico` + `--exclude-module=PySide6/shiboken6`, e `exe_probe.py` sem `qt()` com guarda `pyside6_in_build`. |

## 2. Regras e ferramentas no Windows 11
- Leia `AGENTS.md`, `specs/01-clausulas.md`, `specs/backlog.md` e `memory/maquina.md`.
- Use `.venv\Scripts\python.exe`, `.venv\Scripts\ruff.exe` e `.venv\Scripts\python.exe -m mypy`; para `cargo` sem
  Developer Prompt, `scripts/build_tauri.py` injeta `~/.cargo/bin` e `Visual Studio\...\SDK\ScopeCppSDK\vc15`.
- No PowerShell 5.1, encadeie comandos com `;` + `$LASTEXITCODE` e faça commits via `git commit -F <arquivo>` (UTF-8
  sem BOM).
- Nunca gere novo instalador/`--zip` de distribuição nem faça `git push` sem o OK explícito do dono (`CP13`, `CP16`).

## 3. Fechamento final na máquina alvo (Core Ultra 5 235U)
1. **Ambiente limpo sem PySide6**: recriar ou limpar `.venv` com o novo `requirements/windows.txt` (sem `PySide6`,
   `shiboken6`, `pytest-qt`) e rodar `pytest -q --tudo -n 4 --dist loadgroup` + `cargo test` (em `ui/src-tauri/`).
2. **Sondas da casca**: rodar `scripts/tauri_probe.py --tauri --http --sse --shots --recovery` (e `--record 1800` fora
   de chamada para critério 25 da F6.3).
3. **Empacotamento `0.26.0` (somente após OK explícito do dono, `CP13`)**: instalar `requirements/build-windows.txt`,
   rodar `scripts/build_exe.py --zip`, validar `listener-meet-core.exe --probe` (`ok: true`, `pyside6_in_build: false`,
   `tests_in_build: false`), testar subida isolada de `listener-meet.exe` sem `.venv` e fazer `git push`.
