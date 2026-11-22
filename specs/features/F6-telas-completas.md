# F6 — Telas completas e UX de fábrica

Status: implementada (0.18.0, 2026-11-22; D-120, D-121)
CPs: CP3, CP5, CP7, CP8, CP9, CP11, CP12, CP14, CP15
Quando ler: ao mexer na janela principal, perfis de voz, configurações, player, reunião unificada ou manutenção do banco.

## O que foi entregue
1. **Janela principal unificada (`MainWindow`, `U-191`)**:
   - `listener/ui/main_window.py` + `listener/ui/main_host.py` + `listener/ui/queue_indicator.py`: barra lateral Fluent
     (`theme_nav`, zero QSS global) com `Gravar`, `Histórico`, `Perfis` e `Configurações`, instanciação preguiçosa e
     indicador vivo da fila no rodapé. `OpenTarget.PROFILES` e `Target.PROFILES` integrados à instância única e bandeja.
   - `WarmupPane` (`listener/ui/warmup_pane.py`) rolável com rodapé `"Gravar"` fixo a 150 % DPI, grade 2×2 no ao vivo,
     opções secundárias recolhidas (`Collapsible`) e ciclo explícito `activate()` / `deactivate()` / `reset_session()`.
     `WarmupDialog` (`warmup.py`) vira fachada fina com suporte não-modal fora da captura (`D-065`) para chamadas ativas;
     `SummaryDialog` abre sem bloqueio modal no controlador.
2. **Perfis de voz completos (`ProfilesPage`, `EMBED_RANGE`, `U-007`)**:
   - `listener/pipeline/profile_ops.py`: `merge_people`, `split_profile` (+ `suggest_split_groups`) e `delete_person`
     escolhendo entre manter nomes nas reuniões antigas (`clear_person`, mantendo esquema v12) ou apagar tudo (`forget`).
   - `listener/pipeline/embed_range.py` + `runner.py`: execução real de `JobKind.EMBED_RANGE` com decodificação de
     intervalo, `embedder.embed` e gravação `EmbeddingSource.ENROLL`.
   - `listener/pipeline/unknown_voices.py` + `listener/ui/unknown_voices_view.py`: caixa de "Vozes desconhecidas" de
     todas as reuniões agrupadas por similaridade (`group_samples`), com reprodução e atribuição em lote (`U-007`).
   - `listener/ui/profiles_page.py` + `profiles_actions.py`: cartão fixo `"Você"` no topo, lista com contagem de
     reuniões/amostras sem N+1, amostras tocáveis no `Player`, criar/editar/mesclar/separar/apagar e cadastrar trecho.
3. **Reunião unificada, player avançado e busca local (`U-188`, `U-189`, `U-190`)**:
   - `listener/ui/voices_pane.py` integrado como aba `"Vozes"` na `MeetingWindow` (eliminando duplicação de abas de LLM;
     `ReviewDialog` vira fachada compatível sobre `VoicesPane`).
   - `listener/ui/player_speed.py` (WSOLA puro em `numpy`, CP14), `Player.seek_to`/`set_speed` e `PlayerBar` com scrubber
     clicável e velocidade `1x` / `1,25x` / `1,5x` / `2x`.
   - `listener/ui/find_bar.py` (`Ctrl+F` nas abas da reunião), margem de 20 px na leitura da ata e transcrição sem zebra.
4. **Configurações totais (`CP8`), tema manual (`U-014`), manutenção de banco (`U-010`) e assistente (`U-013`)**:
   - `SettingsPane` (`settings_min.py`, com `SettingsDialog` fachada), botão `"Restaurar padrões"`, captura direta de
     atalhos (`settings_hotkeys.py`), presets editáveis (`settings_presets.py`) e glossário multilinha (`settings_editors.py`).
   - `ui.theme` (`"system" | "light" | "dark"`) com `theme.set_preference` em tempo real (Contraste Alto prevalece) e
     aplicação na partida (`app.py`).
   - `listener/store/maintenance.py` + `settings_db.py`: projeção de uso 30/90/365 dias, backup online via
     `sqlite3.Connection.backup` com progresso/cancelamento/verificação e remoção de `-wal`/`-shm` no destino, mover
     banco sem apagar a origem (`CP3`) e `bootstrap.write_db_dir` atômico (`os.replace`).
   - `listener/ui/wizard_app.py`: escolha opcional do app de reunião preferido no assistente (`U-013`).

## Verificação
- `ruff check .`: 0 erros; `mypy` (Windows) e `mypy --platform linux`: 0 erros em 552 arquivos.
- Suíte completa (`pytest -q --tudo -n 4 --dist loadgroup`): 2.140 passed, 9 skipped.
- Revisão independente do diff fechou 9 defeitos reais (`D-121`). Itens de uso real registrados em `specs/backlog.md`.
