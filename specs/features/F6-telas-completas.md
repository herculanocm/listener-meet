# F6 — Telas completas e UX de fábrica

Status: aprovada (2026-11-22, D-120 — delegação do dono)
CPs: CP3, CP5, CP7, CP8, CP9, CP11, CP12, CP14, CP15
Quando ler: ao implementar ou verificar esta fase.

## Objetivo
Entregar a experiência completa de aplicativo desktop sem terminal: janela principal unificada (`MainWindow`) com
navegação lateral (`Gravar`, `Histórico`, `Perfis`, `Configurações`) e indicador vivo da fila; gerenciamento completo
de perfis de voz (cartão "Você", amostras, trecho livre `embed_range`, mesclar, separar, apagar mantendo ou removendo
nomes e caixa "Vozes desconhecidas", `U-007`); `WarmupPane` sem estouro a 150 % DPI e fluxos sem bloqueio modal;
reunião aberta unificada com aba `Vozes`, scrubber clicável, velocidade (`1x` a `2x`) e busca `Ctrl+F`; configurações
totais (`CP8`) com atalhos por captura, presets editáveis, glossário fixo, projeção/backup/mover banco (`U-010`), tema
manual (`U-014`) e app preferido no assistente (`U-013`).

## Escopo e arquitetura por lote (Onda 1 paralela + Onda 2 integração)

### Lote 6A — Reunião unificada, Player (scrubber e velocidade) e busca `Ctrl+F`
1. **Revisão de vozes integrada (`VoicesPane` + aba `Vozes` na `MeetingWindow`, `U-188`)**:
   - Extrair de `listener/ui/review.py` o widget reutilizável `VoicesPane(ReviewActionsMixin, QWidget)` em
     `listener/ui/voices_pane.py`, mantendo todos os atalhos de teclado (`Enter`, `L`, `O`, `N`, `I`, `Espaço`, setas),
     cartões, ações, "Concluir revisão" e recarga.
   - `ReviewDialog` passa a compor `VoicesPane` na aba 0, preservando 100 % dos atributos e métodos usados pelos testes
     existentes.
   - `MeetingWindow` adiciona a aba `"vozes"` (`"Vozes"`) hospedando `VoicesPane` (sem duplicar as abas de LLM do
     `ReviewDialog`), conectada ao mesmo `PlayerBar` e recarregando transcrição/linha do tempo/resumo após confirmar
     vozes. O botão `"Revisar falantes…"` abre a aba `"vozes"` da própria janela quando não houver callback externo.
2. **Player com scrubber clicável e velocidade (`1x`, `1,25x`, `1,5x`, `2x`, `U-189`)**:
   - Módulo puro `listener/ui/player_speed.py`: velocidades `SPEEDS = (1.0, 1.25, 1.5, 2.0)` e algoritmo OLA/WSOLA puro
     em `numpy` (CPU-only, zero dependência nova, CP14) que acelera blocos PCM sem alterar o tom.
   - `PlaybackEngine` e `Player` ganham `seek_to(t_ms: int)` (busca absoluta) e `set_speed(speed: float)`; `PlayerState`
     recebe `speed: float = 1.0`. O cálculo de posição avança na taxa `speed` para manter destaque contínuo da
     transcrição e da linha do tempo sincronizados.
   - `PlayerBar` (`listener/ui/player_bar.py`) adiciona scrubber horizontal clicável (salto direto no ponto clicado, sem
     brigar com o timer durante arraste) e botão de velocidade (`1x`, `1,25x`, `1,5x`, `2x`).
3. **Busca local `Ctrl+F` e acabamento de leitura (`U-190`)**:
   - Novo widget `FindBar(QWidget)` em `listener/ui/find_bar.py` (`Ctrl+F` abre e foca, `Enter` próximo, `Shift+Enter`
     anterior, `Esc` fecha, contador `n de m`), atuando na aba ativa da `MeetingWindow` (`TranscriptTab`, `TextTab` de
     ata/resumo, `ActionsTab`, `MarkersTab`).
   - `MinutesTab` / `TextTab` aplica `setDocumentMargin(20)` para respiro de leitura; `TranscriptTab` desativa alternância
     pesada de linhas (zebra) mantendo seleção e destaque de reprodução limpos.

### Lote 6B — Perfis de voz (`ProfilesPage`), `EMBED_RANGE` e "Vozes desconhecidas" (`U-007`)
1. **Operações de domínio e armazenamento (`store/people.py`, `store/profiles.py`, `pipeline/profile_ops.py`)**:
   - Consultas agregadas sem N+1: resumo por pessoa (`meeting_count`, `sample_count`, `has_profile`) e metadados de
     amostras (`id, meeting_id, segment_id, cluster_id, source, platform, created_at`) para tocar áudio da amostra.
   - **Mesclar perfis (`merge_people(keep_id, drop_id)`)**: transação atômica transferindo `voice_embeddings` (mesmo
     modelo), `segments.person_id`, `clusters.person_id`, `clusters.llm_person_id`, `captions.person_id`,
     `action_items.owner_person_id` e `meetings.expected_people_json`, atualizando `profiles.refresh()`, invalidando o
     cache de referências (`F5.28`), gravando `revisions` e `people.max_id`, e devolvendo os `meeting_id`s afetados.
   - **Separar perfil (`split_profile(person_id, sample_ids, new_name, ...)`)**: move as amostras selecionadas (ou um
     subgrupo sugerido por `group_samples`) para uma nova pessoa (ou destino existente), atualiza `clusters`/`segments`
     ligados aos `cluster_id`s movidos, refaz `profiles.refresh()` nos dois lados e invalida o cache.
   - **Apagar pessoa com escolha (`CP3`, sem migração de esquema)**:
     - Apagar tudo (esquecimento LGPD): `store.people.forget(person_id)` (remove pessoa, perfil e nomes nas reuniões).
     - Apagar só o perfil de voz (manter nome nas reuniões antigas): `store.profiles.clear_person(person_id)` remove
       `voice_embeddings` e `voice_profiles`, invalida o cache e mantém o nome em `people` e nas reuniões históricas.
2. **Trecho livre (`JobKind.EMBED_RANGE`, `pipeline/embed_range.py` + `pipeline/runner.py`)**:
   - Implementa o job `EMBED_RANGE` lendo `params_json` (`person_id`, `channel`, `t0_ms`, `t1_ms`), decodificando o áudio
     no intervalo `[t0_ms, t1_ms)` via `store.get_chunks_range`, extraindo o vetor com `deps.embedder().embed(...)` e
     gravando amostra `EmbeddingSource.ENROLL` via `store.profiles.confirm(...)` + invalidação do cache.
3. **Caixa de "Vozes desconhecidas" (`U-007`, `pipeline/unknown_voices.py`)**:
   - Coleta clusters `sem_nome` / `ambíguo` (do job vigente de cada reunião, `merged_into IS NULL`, `centroid IS NOT NULL`,
     excluindo `L/ME`) e agrupa por similaridade com `group_samples(vectors, ref_cos, max_refs=None)`.
   - Permite ouvir trechos de cada grupo e atribuir todos os clusters do grupo em lote a uma pessoa existente ou nova.
4. **Interface `ProfilesPage(QWidget)` (`ui/profiles_page.py`, `ui/profiles_actions.py`, `ui/unknown_voices_view.py`)**:
   - Cartão fixo **"Você"** no topo (editar nome, cargo, empresa, e-mail e ouvir/gerenciar amostras de voz).
   - Lista de pessoas com busca, contagem de reuniões/amostras, painel de ficha, lista de amostras tocáveis no `Player`,
     ações: criar pessoa, cadastrar trecho de áudio (`EMBED_RANGE`), editar ficha/renomear, mesclar, separar e apagar
     (diálogo explícito escolhendo entre manter o nome nas reuniões antigas ou apagar tudo).
   - Aba/seção **"Vozes desconhecidas"** (`U-007`) com os grupos por similaridade.

### Lote 6C — Configurações totais (CP8), tema manual (`U-014`), manutenção de banco (`U-010`) e assistente (`U-013`)
1. **Tema manual (`U-014`) e `bootstrap.py` atômico**:
   - Nova chave `ui.theme` em `listener/config/defaults.py` (`"system" | "light" | "dark"`, `SettingScope.NOW`).
   - `theme.set_preference(mode)` em `listener/ui/theme.py` alternando `_STATE.forced` e reaplicando paleta/tokens em
     tempo real sem reiniciar (Contraste Alto continua prevalecendo).
   - `ThemeStyle` (`listener/ui/style.py`) ganha suporte ao estilo limpo de seleção arredondada para a barra lateral
     (`theme_nav`, zero QSS global, `D-061`).
   - `bootstrap.write_db_dir` (`listener/config/bootstrap.py`) grava de forma atômica via arquivo temporário + `os.replace`.
2. **Manutenção do banco (`listener/store/maintenance.py`, `U-010`)**:
   - Projeção de tamanho: usa `store.db_sizes()` + duração total das reuniões (`meetings.duration_ms`) e espaço livre em
     disco para calcular MB/hora de reunião e projeção para 30/90/365 dias.
   - Backup online seguro: `sqlite3.Connection.backup(dst, pages=64, progress=cb)` para `listener.db` e cada arquivo
     mensal (`audio` e `screen`) em pasta destino, com progresso percentual e cancelamento cooperativo.
   - Mover o banco: verifica ausência de gravação/jobs ativos, copia via backup online validado (`PRAGMA quick_check`
     e contagem de reuniões), grava `bootstrap.write_db_dir` de forma atômica e só remove a origem se o usuário pedir ou
     mantém cópia segura (CP3).
3. **`SettingsPane(QWidget)` + CP8 completo (`ui/settings_min.py`, `settings_general.py`, `settings_hotkeys.py`, `settings_presets.py`, `settings_db.py`)**:
   - Extrair `SettingsPane(QWidget)` reutilizável na `MainWindow` mantendo `SettingsDialog` como wrapper compatível.
   - Marca explícita `"aplica agora"` / `"na próxima gravação"` em toda configuração editável + botão `"Restaurar padrões"`.
   - `HotkeyEditor` (`settings_hotkeys.py`) capturando combinações de teclas diretamente (com `Backspace`/`Esc` para
     limpar e validação via `platform.hotkeys().validate()`).
   - Editor completo de presets por plataforma (`settings_presets.py`: criar, editar, renomear, apagar preset).
   - Editor confortável do glossário fixo (`pipeline.glossary` multilinha / lista serializada em vírgulas).
   - Seletor de tema (`Sistema`, `Claro`, `Escuro`) com aplicação imediata e painel "Banco de dados" (`settings_db.py`)
     com tamanho, projeção, botão `"Fazer backup…"` (barra de progresso + cancelar) e `"Mover pasta do banco…"`.
4. **Assistente de primeiro uso (`U-013`, `ui/wizard.py` + `ui/wizard_app.py`)**:
   - Novo passo opcional "App de reunião preferido" (Teams, Zoom, Google Meet no navegador, Sistema inteiro ou escolher
     depois), salvando o preset/fonte padrão inicial sem quebrar a contagem dinâmica de passos nem testes existentes.

### Lote 6D — `WarmupPane` (150 % DPI) e `MainWindow` unificada (`U-191`)
1. **`WarmupPane(SourceChoiceMixin, QWidget)` (`ui/warmup_pane.py`, `ui/warmup.py`, `warmup_live.py`, `warmup_source.py`, `warmup_screen.py`)**:
   - Miolo (`mic_box`, `src_box`, `meet_box`, `screen_box`) dentro de `QScrollArea(widgetResizable=True, NoFrame)` e
     rodapé (`SETUP`, caixa `"Gravar a tela"`, `"Gravar"` / `"Cancelar"`) fixo fora da rolagem (sempre visível a 150 % DPI).
   - `LiveBoxes.row()` em grade 2x2 (`QGridLayout`), evitando estouro horizontal.
   - Opções secundárias (Idioma, Termos prováveis, Objetivo) organizadas de forma compacta/recolhível mantendo todos os
     atributos públicos esperados pelos testes.
   - Métodos explícitos `activate()` / `deactivate()` liberando microfone, `SourceTable` e prévia de tela ao sair da aba.
   - `WarmupDialog` vira wrapper fino sobre `WarmupPane`, aceitando modo **não-modal** (`D-065`, fora da captura) quando
     aberto por chamada ativa, mantendo `exec()`/atributos compatíveis com os 19 testes existentes.
2. **Shell `MainWindow` + indicador vivo da fila (`ui/main_window.py`, `ui/queue_indicator.py`, `model.py`)**:
   - `OpenTarget` ganha `PROFILES = "profiles"`.
   - `MainWindow(QWidget)` com barra lateral Fluent (`theme_nav`: `Gravar`, `Histórico`, `Perfis`, `Configurações`),
     `QStackedWidget` central e rodapé `QueueIndicator` clicável mostrando estado vivo da fila (ociosa / processando N /
     erro) e abrindo a vista da fila.
   - Recebe fábricas/widgets das 4 páginas para desacoplamento limpo e testa isoladamente na Onda 1.

### Onda 2 — Integração na `main` (`app.py`, `instance.py`, `controller.py`, `tray.py`, `summary.py`)
- `app.py` aplica `theme.set_preference(store.get(SPECS["ui.theme"]))` logo após abrir o `Store`.
- `Controller` adota `MainWindow` como janela principal única (ícone fixado abre `Histórico` na `MainWindow`; bandeja e
  Jump List navegam para a aba certa: `Gravar`, `Histórico`, `Perfis`, `Configurações`; durante chamada ativa pelo
  `CallPrompt`, abre `WarmupDialog` leve não-modal fora da captura `D-065`).
- `Controller.open_review(meeting_id)` abre `MeetingWindow` direto na aba `"vozes"`; `SummaryDialog` abre sem bloqueio
  modal quando chamado no fluxo interativo do controlador (mantendo compatibilidade direta em testes).
- Verificação completa (`ruff check .`, `mypy`, `mypy --platform linux`, `pytest -q --tudo -n 4 --dist loadgroup`),
  revisão independente do `git diff` e fechamento (`0.18.0`).

## Fora de escopo
- Copiloto com memória contínua e micro-RAG ao vivo (`F6.1`).
- Aprendizado pelo uso e 2ª opinião por áudio (`F6.2`).
- Suporte nativo Linux/macOS (`F7`) e tradução da interface (`specs/roadmap.md`).

## Critérios de aceite
- Toda funcionalidade da F6 acessível pela `MainWindow` sem abrir terminal (`G6`), com zero QSS global (`D-061`), zero
  `.connect(lambda ...)` prendendo `self` (`D-062`) e zero dado pessoal no log (`D-053`).
- `WarmupPane` exibe o botão `"Gravar"` visível dentro de 720 px de altura (equivalente a notebook 1080p a 150 % DPI).
- `EMBED_RANGE`, `merge_people`, `split_profile`, `clear_person` (manter nomes) vs `forget` (apagar tudo), `unknown_voices`,
  `maintenance.backup_db` / `project_storage`, `Player` (`seek_to`, `set_speed`), `FindBar` (`Ctrl+F`), `VoicesPane` na
  `MeetingWindow`, `HotkeyEditor`, `SettingsPane`, `ui.theme` e `FirstRunWizard` (app preferido) cobertos por testes
  automatizados, com toda a suíte `--tudo`, `ruff` e `mypy` (Windows + Linux) verdes.

## Decisões registradas (delegadas sob D-064 / D-120)
- **Manter nome ao apagar pessoa sem migração de esquema (mantém v12):** "Apagar só o perfil de voz (manter nome nas
  reuniões antigas)" apaga `voice_embeddings` e `voice_profiles` e preserva o registro em `people`; "Apagar tudo (LGPD)"
  executa `PeopleRepo.forget`.
- **Velocidade do player sem dependência nova (CP14):** OLA/WSOLA puro em `numpy` (`player_speed.py`) com velocidades
  `1x`, `1,25x`, `1,5x` e `2x`.
- **Compatibilidade dos diálogos existentes:** `HistoryWindow`, `QueueDialog`, `ReviewDialog`, `WarmupDialog` e
  `SettingsDialog` permanecem como fachadas finas sobre os novos panes (`HistoryPage`, `VoicesPane`, `WarmupPane`,
  `SettingsPane`) para preservar testes e o fluxo leve fora da captura (`D-065`).
