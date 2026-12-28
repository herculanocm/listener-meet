# Changelog

O que cada versão entregou, da mais nova para a mais antiga. A versão mora em `listener/__init__.py`: a minor sobe a
cada feature e a patch a cada correção (D-081). O contrato de cada feature está em `specs/features/`.

## 0.51.0 (2026-12-27)

- F6.32, D-189, U-255. Em **Configurações → Chaves & Provedores → OpenAI**, os GPTs mais recentes
  da conta aparecem primeiro. Após 1 hora, entrar na seção ou voltar à janela atualiza a lista.
  **Buscar modelos** antecipa a consulta. A escolha dos modelos rápido e forte continua manual.
- Sem rede, a última lista válida da mesma conta continua disponível. As sugestões locais incluem
  GPT-6.3 Astra, GPT-6.2 Sol, GPT-6.1 Terra e GPT-6 Luna, com preços Standard por contexto.

## 0.50.0 (2026-12-27)
- `F6.31` (`D-186`, `D-187`): faixas paralelas no job pesado como opção avançada, com o padrão em série (esquema SQLite `v16` mantido, zero dependências novas):
  - Fila, Workers & Pipeline (`listener/pipeline/{lanes,jobbase,runner,base,models,whisper,types}.py`, `listener/config/defaults.py`):
    - `pipeline.parallel_streams` (1 a 3, padrão `1`): com `> 1`, vozes (diarizar, casar, vetor do usuário), Whisper do R e Whisper do L rodam em faixas dentro do mesmo job, dividindo `pipeline.torch_threads` por `plan_lanes` (12 dá `4/4/4`, Whisper com `num_workers = 2`); com o transcritor pela LLM, uma faixa de transcrição em paralelo às vozes; sem token do Hugging Face, R e L em paralelo.
    - `LaneState`: conexão SQLite por faixa, coluna `step` com a transcrição só depois dos clusters gravados (o `voices_ready` segue valendo), lease com uma faixa só calculando, pausa manual e `pause_on_record` em todas, falha e cancelamento derrubando as irmãs no gancho seguinte e vigia de progresso por faixa; fábricas de `PipelineDeps` e carga do Whisper com trava, modelos aquecidos na thread do job e `timings_json.lanes` só em faixas.
    - Sonda `probe_perf.py concurrency` (`scripts/perf/m_concurrency.py`) para o lote 0.
  - Medida (máquina alvo, cópia do banco, `[fato]`): na reunião de 30 min, faixas `1.260 s` contra `1.319 s` em série (razão `0,955`, portão `<= 0,75` não atingido), RSS de pico `3.789` contra `4.074` MB; com as mesmas threads por modelo, as faixas dão a mesma saída de uma das execuções em série; a disputa por núcleo (2 P-cores) come o ganho. Por isso o padrão é `1` (`D-187`); medidas completas na spec.
  - Verificação antes da integração (como `0.40.0` local, Windows 11 `[fato]`): revisão independente com `0` bloqueios, `ruff check .` 0, `mypy` win/linux 0 (`433` arquivos), `20` testes novos em `tests/test_f631_lanes.py` e suíte completa `1.557 passed, 9 skipped` e `1` falha (`deps_key` desatualizado em `tests/test_worker.py`, corrigido e rerodado com `--tudo`: `11 passed`).
  - Numeração (`D-188`): fechada como F6.20 e `0.40.0` nos commits locais `409063a` a `820e84e` e renumerada ao integrar a `0.49.0`, que já usava esses números.
  - Verificação após a integração (Windows 11, 2026-12-27, `[fato]`): `ruff check .` 0, `mypy` win/linux 0 (`462` arquivos) e suíte completa `1.669 passed, 9 skipped` e `1` falha que vinha do `origin/main` (o `Tap` falso de `tests/test_win32_devices.py` sem `_backend`, D-176), corrigida no teste.

## 0.49.0 (2026-12-27)

- F6.29, D-185, U-253. Em **Resumo & Ata**, confira o provedor, os modelos e o custo estimado antes
  de enviar imagens à IA. Retire quadros, envie só texto ou cancele. A prévia usa apenas dados locais.
- A seleção acompanha o pedido adiado. Se o modelo ou os quadros mudarem, o app pede nova conferência
  antes de enviar imagens. O atalho após a gravação agenda a ata sem telas.
- Uma falha na ata não dispara o envio de edições anteriores para atualizar o memorando de estilo.

## 0.48.0 (2026-12-26)

- F6.28, D-184, U-252. Em **Atividade → Produtividade**, filtre por série, período e modelo para
  consultar o tempo em reuniões, atas sem decisão, temas recorrentes, ações pendentes e tempo de resolução.
  Abra as contagens para conferir as reuniões de origem.
- Confira custos e edições por modelo, revisões de voz e aceites de sugestões. O painel mostra as amostras
  e separa chamadas sem preço das gratuitas. A consulta usa só os dados locais e não gera chamadas de IA.

## 0.47.0 (2026-12-26)

- F6.27, D-183, U-251. **Resumo & Ata** sinaliza falta de evidência, identidade incerta, responsável
  ambíguo, data indefinida e possível contradição na série. Ouça as falas, revise a voz, corrija o item
  ou confirme manualmente. A conferência é local.
- Antes de exportar um documento com a ata, confira as pendências, cancele ou prossiga com a versão salva.
  O editor também permite corrigir destaques e próximos passos. Substituir um prazo relativo por uma data
  atualiza o Markdown mesmo depois de reprocessar a reunião.

## 0.46.0 (2026-12-26)

- F6.26, D-182, U-250. **Perguntar à base** mostra quantas reuniões estavam no recorte, quantas foram
  citadas e se a resposta usou SQL, busca por palavras ou busca híbrida. A IA só pode restringir a seleção.
- **Ver dados** mostra as contagens de transcrição, texto indexado, vetores e fila na época da pergunta.
  Reindexar preserva essas contagens. Consultar a cobertura não gera cobrança de IA. Respostas antigas
  ficam identificadas como sem medição.

## 0.45.0 (2026-12-26)

- F6.25, D-181, U-249. O **Radar de compromissos** em **Ações** separa suas tarefas, entregas aguardadas,
  ações de terceiros e itens sem responsável vinculado. Marque **Aguardar entrega** para acompanhar uma ação.
- Filtre por série, responsável e período. Confira recorrências, prazos renegociados e propostas de conclusão
  ou descarte com acesso às falas. Os vínculos confirmados preservam cada origem e contam uma vez no total.
  O radar funciona localmente, sem chamadas à IA.

## 0.44.0 (2026-12-26)

- F6.24, D-180, U-248. Ao gerar uma ata de série, o app pode sugerir mudanças de decisão, responsável
  ou prazo. Em **Resumo & Ata → Mudanças na série**, ouça as duas falas, confirme a mudança, marque
  decisões distintas ou deixe a revisão para depois. As confirmações aparecem no Pré-voo.
- A geração pode enviar ao provedor até 8 itens de 3 reuniões anteriores da mesma série, com trechos das
  falas. A revisão é local, preserva as atas e pede nova conferência se uma das versões mudar.

## 0.43.0 (2026-12-26)

- F6.23, D-179, U-247. No **Pré-voo**, escolha uma série e abra **Memória do projeto** para comparar
  decisões, pendências e ações das duas últimas atas válidas. O cartão indica reuniões sem ata ou em
  revisão e permite ouvir até 12 segundos de cada fala vinculada.
- Confira responsáveis, ações vencidas e concluídas e o histórico de prazos editados. Ações parecidas
  entre reuniões aparecem como perguntas. A comparação é local, sem chamadas à IA ou alterações nas atas.

## 0.42.0 (2026-12-26)

- F6.22, D-178, U-246. Em **Configurações → Busca & Banco**, indique uma pasta nova ou vazia para o backup.
  Acompanhe o progresso, cancele ou confira o resultado por arquivo. A cópia inclui as chaves de API.
- Antes de publicar, o app confere integridade, vínculos e cobertura do áudio e lê amostras das reuniões
  mais antiga e mais recente com duração registrada. Gravação e backup se excluem. Destinos ocupados ou
  sincronizados reconhecidos são recusados. O serviço exige o destino e devolve o estado de uma operação
  assíncrona. O cancelamento identifica a operação.

## 0.41.0 (2026-12-26)

- F6.21, D-177, U-245. A ata editada passa a orientar o briefing, a busca e os próximos resumos solicitados.
  Salvar é local. Decisões, pendências, responsáveis e prazos podem ser conferidos por item.
- O editor compara versões entre janelas, mantém o rascunho em conflito e preserva o texto original,
  as evidências e o estado das ações. O serviço exige a versão na gravação da ata.
- As duas entregas mantêm o esquema v16 e as dependências existentes.

## 0.40.0 (2026-12-26)

- F6.30, D-175. O Pré-voo do Teams sugere o assunto e o início agendado no horário local, por exemplo
  **Planejamento — 26/12/2026 14:30**. Sem correspondência segura, mantém o assunto da janela.
- F6.20, D-174 e D-176. O Pré-voo usa os convidados do evento selecionado mesmo ao gravar imediatamente.
  **Incluir telas** também vale para a ata necessária ao resumo, inclusive após adiamento ou nova tentativa.
- A gravação confirma o mudo no microfone aberto, preserva o mudo externo e avisa se passar a captar o sistema
  inteiro. O Workspace exibe o progresso do áudio processado e salvo por canal.
- Uma falha fatal de captura gera aviso e marca a reunião como interrompida ao parar. Os trechos já codificados
  e pendentes têm nova tentativa de gravação. Sem migração de banco ou dependência nova.

## 0.39.0 (2026-12-14)
- `F6.19` (`D-173`, `U-237` a `U-241`): filas paralelas no worker leve, faixa rápida `embed_range`, vigia de progresso no worker pesado e transições explícitas de estado da reunião, da fila e do índice RAG (esquema SQLite `v16` mantido, zero dependências novas):
  - Fila, Workers & Pipeline (`listener/store/{jobs,jobs_sql}.py`, `listener/pipeline/{light_pool,worker,index_steps,llm_steps,llm_context,llm_tasks,llm_audio,jobbase,runner,runner_reprocess}.py`, `listener/platform/{base.py,common/process.py,win32/processes.py}`):
    - Faixa rápida `(kind != 'embed_range'), (kind = 'index'), SWEEP_LAST_SQL, id` em `JobsRepo.claim` para cadastro de voz não esperar transcrições longas pendentes, mantendo concorrência `1` no worker pesado (`CP14`), e `claim(..., max_running, distinct_meeting=True)` + `get_many`, `max_id` e `terminal_after`.
    - Pool concorrente `serve_light_pool` em `--worker --light` contínuo: múltiplos `JobKind.LLM` de reuniões distintas em paralelo (serializados por `meeting_id`) sob `BoundedSemaphore(llm.max_parallel)` global do processo, `1` slot independente de `JobKind.INDEX` com `store.close_thread()` e preempção cooperativa do `e5-small` local quando há `LLM` ativo, mais grafo `LlmJobRunner` com `IDENTIFY` em paralelo a `REVISE -> MINUTES -> (EXECUTIVE, PRE_SUMMARY, TITLE)`.
    - Vigia de progresso em `BaseJobRunner` (`stall_timeout_s = 300 s`, isento em pausa, com `dump_all_threads()` e `os._exit(70)` no worker pesado), cancelamento cooperativo (`<= 0,25 s`) em `LLMAudioTranscriber`, limpeza correta de `segments.person_id`/`role_at_time` em `_transport_decisions` para clusters `IGNORED` ou mesclados sem nome, e divisão modular de `runner.py` e `llm_steps.py` abaixo de `400` linhas.
  - Serviço & Interface (`listener/service/{queue_ops,meetings_api,search_queue_api,rag_api,providers_api,settings_api,router,router_sub}.py`, `ui/src/pages/meeting/{RequestStateBanner,MeetingDocPanel,MeetingHeader,MeetingDetailContent,useMeetingActions}.tsx/.ts`, `ui/src/pages/{ActivityPage,SettingsPage,settings/RagIndexCard}.tsx`):
    - `QueueWatcher` exato sem limite de 50 jobs ativos, varredura assíncrona `rag.index.sweep` na partida e pós-gravação, `launch_worker` guiado por `Platform.is_pid_alive` (`OpenProcess(SYNCHRONIZE)` no Win32, janela de `600 s` no leve vivo), `on_llm_provider_ready` ao ativar chave de IA e rotas `/api/rag/{status,complete,reindex}`.
    - `U-237`: banners `request_states` (*Gerando*, *Aguardando* com *"Gerar agora mesmo assim"* quando a transcrição vigente está pronta, *Falhou* com retentativa e dica de prompt customizado, *Desatualizado* com *"Atualizar"*) e escolha de modo na ata com vozes pendentes.
    - `U-238`: emissão de `voices_ready` pós-`match` e banner *"Revisar vozes agora"* enquanto o Whisper ainda transcreve.
    - `U-239`: troca atômica de idioma em `PATCH /api/meetings/{id}` via `request_reprocess` e seletor compacto no cabeçalho da reunião com *"Cancelar troca"*.
    - `U-240` e `U-241`: selo *"cancelando…"* imediato e `retry(reset_config=True)` em **Atividade**, e cartão **"Índice da busca"** em **Configurações → Busca & Banco**.
  - Verificação (`0.39.0`, Windows 11 `[fato]`): revisão independente (`research`) com `0` bloqueios após `423f32a`, `ruff check .` 0, `mypy` win/linux 0 (`431` arquivos), `npm run typecheck` e `vite build` 0, `probe.mjs` (`budget` `270,88 KB <= 280 KB`, `contrast` `252` pares `0` falhas, `layout 640x480` `ok: true`, `flows f619` `ok: true`) e suíte completa `pytest -q --tudo -n 4` `1.536 passed, 11 skipped` (`0` falhas); validação em sessão real com chaves/modelos registrada em `specs/backlog.md`.

## 0.38.0 (2026-12-10)
- `F6.18` (`D-171`, `U-234` a `U-236`): contatos, cargos e agenda do dia opcionais e somente leitura via Microsoft 365 (OAuth PKCE + Graph API), feed `.ics` e importação local (CSV, vCard e JSON de Power Automate), sob exceções controladas `CP4` e `CP10`:
  - Domínio, Plataforma & Configuração (`listener/integrations/{__init__,models,contacts_sync,ics,import_local,m365_oauth,m365_graph,calendar_resolver}.py`, `listener/platform/win32/dpapi.py`, `listener/store/{people,settings}.py`, `listener/config/defaults.py`):
    - OAuth 2.0 PKCE (`S256`) no navegador com callback efêmero `127.0.0.1:0` (`300 s`), escopos `offline_access User.Read People.Read Calendars.Read` (+ `User.Read.All` opcional), tratamento explícito de Admin Consent (`AADSTS65001` em HTTP `403`) e `refresh_token` cifrado via Windows DPAPI `CurrentUser` (`dpapi:<base64>`) no SQLite.
    - Parser `.ics` RFC 5545 puro (`VEVENT`, `TZID` Windows/IANA, `RRULE`, `EXDATE`, `ATTENDEE`, `https://` ou local) e importadores locais para CSV (`,`/`;`, UTF-8/BOM e `latin-1`), vCard e JSON Power Automate (limite `5 MB`), sem dependências novas (`CP14`).
    - Motor de sincronização `contacts_sync.py` com prévia obrigatória, `PeopleRepo.find_by_email` e detecção de homônimos em `skipped_ambiguous`, modo padrão `existing_and_meetings`, preservação de `is_me`/`nickname`/`notes`/`voice_profiles`/`segments.role_at_time` (`D-016`), histórico em `revisions(author='integracao')` e `0` vazamentos em log (`D-053`).
  - Serviço & Interface (`listener/service/{integrations_api,settings_api,router}.py`, `ui/src/api/types/integrations.ts`, `ui/src/pages/settings/IntegrationsSection.tsx`, `ui/src/components/ContactsSyncModal.tsx`, `ui/src/pages/PeoplePage.tsx`, `ui/src/pages/preflight/*`):
    - Rotas `/api/integrations/{status,calendar/today,m365/connect,m365/test,m365/disconnect,contacts/preview,contacts/apply}` com cache de agenda em memória (`300 s`).
    - `U-234`: aba **Configurações → Integrações** com os cartões M365, link `.ics` mascarável e importação local/modelo Power Automate.
    - `U-235`: botão **"Importar / Sincronizar"** em **Pessoas & Vozes** abrindo modal com prévia de novos, atualizados e ambíguos antes de gravar.
    - `U-236`: faixa **"Agenda de hoje"** no Pré-voo preenchendo **Título** (*"Sugerido pela agenda"*) e **Participantes esperados** no evento ativo, respeitando precedência `manual > agenda (F6.18) > janela Teams (F6.17)`.
  - Verificação (`0.38.0`, Windows 11 `[fato]`): `ruff check .` 0, `mypy` win/linux 0 (`424` arquivos), `npm run typecheck` 0, `vite build` 0 (`4,81 s`), `probe.mjs budget` (`270,88 KB <= 280 KB`), `flows f618`, `f617` e `1i` `ok: true`, DPAPI Win32 + `log_privacy.py` `0` vazamentos e `pytest -q --tudo -n 4` `1.520 passed, 9 skipped` (`85,71 s`); teste com tenant M365 real e feed `.ics` registrado em `specs/backlog.md`.

## 0.37.0 (2026-12-10)
- `F6.17` (`D-170`, `U-233`): sugestão automática do título da reunião pela janela do Microsoft Teams (sem login, sem API da plataforma e sem sobrescrever digitação manual):
  - Core & Plataforma (`listener/detect/window_title.py`, `listener/platform/audio_types.py`, `listener/platform/win32/{processes,playing_apps,platform}.py`, `listener/service/devices_api.py`):
    - Extrator puro `clean_teams_title` / `extract_meeting_title` para `ms-teams.exe`, `teams.exe` e navegadores (Edge, Chrome, Firefox, Brave, Opera, Vivaldi com sufixo Microsoft Teams), removendo caracteres invisíveis, contadores `(N) `, sufixos de navegador/Teams e descartando abas de navegação PT-BR/EN (`Chat`, `Calendário`, `Atividade`, etc.) e títulos genéricos, com limite de `160` caracteres.
    - `all_window_titles_by_pid` (`4,8 ms` no Windows 11) + `playing_apps.py` (reduzindo `platform.py` de `612` para `599` linhas), coletando janelas da árvore da raiz e PIDs irmãos do Teams para capturar pop-outs menores que a janela de Chat, e expondo `suggested_title` em `GET /api/devices` com `0` vazamentos no log (`D-053`).
  - Interface (`ui/src/api/types/recording.ts`, `ui/src/pages/PreflightPage.tsx`, `ui/src/pages/preflight/{preflightDraft,usePreflightForm,ContextAndLiveColumn}`):
    - `U-233`: ao selecionar o Teams (clique em fontes, `sourceHint` da `F5.7` ou atualização de `/api/devices`), preenche **Título** quando vazio com indicação *"Sugerido pela janela do Teams"* + *"Limpar"*, preserva texto digitado pelo usuário e oferece chip de 1 clique *"Usar título da janela: «...»"* quando `"Sistema inteiro"` estiver selecionado (ou quando houver título diferente digitado).
  - Verificação (`0.37.0`, Windows 11 `[fato]`): `ruff check .` 0, `mypy` win/linux 0 (`412` arquivos), `npm run typecheck` 0, `vite build` 0 (`20,88 s`), `probe.mjs budget` (`270,88 KB <= 280 KB`), `flows f617` e `1i` `ok: true`, `pytest -q --tudo -n 4` (`1.509 passed, 9 skipped` + `test_service_device_queue.py` `1 passed` isolado); validação interativa em reunião real no New Teams registrada em `specs/backlog.md`.

## 0.36.0 (2026-12-09)
- `F6.16` (`D-169`): otimização do build Windows (`gerar-exe.bat`, `scripts/build_env.py`, `scripts/build_exe.py`, `scripts/build_tauri.py`, `scripts/pyinstaller_hooks/hook-pyannote.audio.py`, `README.md`):
  - Preflight único (`--preflight`) antes de criar `.venv` ou baixar dependências validando Python 3.12+, `npm`, `cargo`, MSVC + Windows SDK, instância aberta e estado git (`sem-git` com fallback automático para `--no-zip`, `.dirty` falhando em `< 2 s` salvo `--no-zip`, mantendo `build_exe.py --zip` estrito sob `D-081`).
  - Descoberta universal de MSVC em `discover_msvc_env` (Visual Studio / Build Tools 2019 e 2022 via `vswhere.exe` e Windows Kits 10, rejeitando shims `Git/usr/bin`/`msys` e preservando fallback `ScopeCppSDK\vc15`) e checagem consolidada `--check-deps` (`uv pip install` ou `pip --prefer-binary` unificado + `npm ci --no-audit --no-fund --prefer-offline`).
  - Caches incrementais reais e saída limpa: `metadata_fingerprint` desacoplado de `listener/**/*.py`, cache `build/exe/ui-dist-cache.json` evitando recompilar Vite quando `ui/` não mudou, logs brutos isolados em `build/exe/logs/` (`pyinstaller.log`, `tauri.log`) com impressão de cauda em falha e `make_fast_zip` atômico (`.zip.tmp` + `Path.replace`).
  - Sem ruído/DLLs inúteis de `torchcodec` (`D-025`): exclusão de `torchcodec` e `pyannote.audio.sample`, hook local filtrando `pyannote.audio.sample*`, filtro `PYTHONWARNINGS` para `libtorchcodec`, e `prune_internal` removendo headers/libs/PDBs/CMake de `_internal/`.
  - Verificação (`0.36.0`, WSL): revisão independente (`research`) `0` bloqueios após correção de `3 corrigir` e `3 sugestão` (`bfa91dc`); `ruff check .` 0, `mypy` Linux/win32 0 (`408` arquivos) e `--explicit-package-bases scripts/build_*.py` 0 (`3` arquivos), `pytest` direcionado `67 passed` (`test_build_exe.py` + `test_build_optimize.py` `43 passed`, `test_about.py`, `test_config.py`, `test_log.py`); validação do `.exe`, `--probe` e `pytest --tudo` no Windows nativo registrada em `specs/backlog.md`.

## 0.35.0 (2026-12-09)
- `F6.15` (`D-168`, `U-231`, `U-232`): exclusão rápida por linha e ações em massa na tela **Reuniões** (sem migração de esquema `v16`):
  - Backend & Serviço (`listener/store/screen_chapters.py`, `listener/media/screen_chapters.py`, `listener/service/{meetings_bulk_api,meetings_api,meetings_list,router,runtime}.py`):
    - `meeting_lock` movido para `listener/store/screen_chapters.py` mantendo a exclusão livre de `PIL` (`CP15`); `DELETE /api/meetings/{id}` alinhado a `pipeline/delete.py` (recusa `gravando`/`pausada`/sessão ativa/`SAVING` com `HTTP 409`, cancela jobs e aguarda worker, preserva perfis de voz e custos, agenda `free_pending` em `_SpaceReclaimWorker` daemon encerrável em `shutdown`).
    - Novo endpoint `POST /api/meetings/bulk` (`delete`, `set_series`, `reprocess`, `delete_screen`, `1..200` IDs deduplicados, processamento item a item com falhas parciais e 1 evento SSE coalescido) e `has_screen` real em `GET /api/meetings` via checagem em lote de `screen_chunks` agrupada por `screen_file` (`9` SQL para 30 reuniões).
  - Interface (`ConfirmActionModal.tsx`, `MeetingsPage.tsx`, `ui/src/pages/meetings/*`, `ui/src/lib/meetingEvents.ts`, `ui/src/api/{client.ts,types/meetings.ts}`, `MeetingDetailContent.tsx`, `useMeetingActions.ts`, `useMeetingData.ts`, `useScreenPlayback.ts`, `MeetingExportMenu.tsx`, `PlayerDock.tsx`):
    - `U-231`: checkbox por linha (`Shift+Clique`), lixeira rápida sem `<button>` aninhado, barra contextual com *"Selecionar todas (N)"* / *"Limpar"*, combo **"Ações em massa"**, atalho **"Excluir (N)"**, atalhos `Esc`/`Delete` e poda ao filtrar/buscar.
    - `U-232`: `ConfirmActionModal` acessível com foco inicial em **"Cancelar"** substituindo `window.confirm` na lista e no detalhe da reunião; classificador `classifyMeetingsChanged` + `"series.changed"` em `SSE_EVENT_NAMES` evitando `GET` em outras janelas.
  - Verificação (`0.35.0`, WSL): revisão independente (`research`, 2 rodadas: `pronto para validação`, 0 bloqueios / 0 `corrigir` após B1 e C1–C4), `ruff check .` 0, `mypy` Linux/win32 0 (`407` arquivos), `pytest` (`79 passed` incluindo Node v24 em `meetingEvents.ts` e privacidade em `tests/log_privacy.py`); validações de Windows (`npm run typecheck`/`build`/`probe`, testes com `PIL` e WebView2) registradas em `specs/backlog.md`.

## 0.34.0 (2026-12-08)
- `F6.14` (`D-166`, `D-167`, `U-229`, `U-230`): nomes curtos consistentes, apelidos (`people.nickname`) e agrupamento visual na transcrição (esquema SQLite `v16`):
  - Esquema & Core (`listener/store/{schema,migrations,core,downgrade,people,db}.py`, `listener/pipeline/{voices,review_person,profile_ops}.py`):
    - Migração `v15 -> v16` adicionando `people.nickname TEXT` (O(1), idempotente, sem interferir na fila/workers) + `MAIN_DOWNS[16]`; divisão limpa de `core.py` -> `migrations.py` (`<= 400 L`) preservando todos os monkeypatches; herança de apelido em `merge_people` (`CP3`); `"nickname"` proibido em `tests/log_privacy.py`.
    - Motor único espelhado 1:1 em `voices.py` e `ui/src/lib/speakerNames.ts`: primeiro nome + desambiguação progressiva, partículas PT/estrangeiras (inclusive na posição 0), limpeza de separadores/parênteses preservando `"Jean-Luc"`, precedência de `nickname` e desempate atômico `role -> company -> tag` (e sobrenome para apelidos duplicados), mais `meeting_display_names` e `role_in_display_name`.
  - Serviço & Vídeo (`listener/service/{meetings_api,review_people_api}.py`, `listener/media/guards.py`):
    - `GET /api/meetings/{id}/transcript` e `/timeline` (agrupando homônimos por `person_id` com `role` tardio) enviam `display_name` mantendo nome completo; `GET /api/meetings/{id}` envia `owner_display_name` nas ações da reunião (página global `/api/actions` mantém nome completo); `GET/POST/PATCH /api/people` e `confirm_voice` (`mode="new"` via `review_person.create_person`) suportam `nickname`; `speeches_for` aplica nomes curtos/apelidos nas legendas MP4/recortes sem duplicar cargo.
  - Interface (`ui/src/pages/meeting/{TranscriptRows,TranscriptPanel,useVirtualRows,useMeetingData,MeetingDocPanel}.tsx/.ts`, `TimelineView.tsx`, `PeoplePage.tsx`, `ui/src/pages/people/*`, `InlineReviewPanel.tsx`, `ui/src/components/review/*`):
    - Agrupamento visual 1:1 de falas consecutivas na Transcrição (`TranscriptRows.tsx` + `useVirtualRows.ts` sem `+ 4` hardcoded, piso `16 px`, `<span className="sr-only">` acessível), limpeza automática de `speakerFilter` obsoleto, `speakerColors` por identidade, Linha do tempo + Ações da reunião alinhadas, e campo opcional **"Como chamar / Apelido"** em **Pessoas & Vozes** e no `InlineReviewPanel`.
- Chaves & Provedores — busca completa na API + Google Gemini 4 (`D-165`, `e436d33`): `POST /api/providers/{id}/models` percorrendo toda a API do Gemini (`page_size=1000`), suporte nativo a `gemini-4-hydrogen`/`neon`/`carbon` (`thinking_level`), combos agrupados e fallback livre para digitar ID.
- Verificação (`0.34.0`, WSL): agente arquiteto independente (2 rodadas) `APROVADO` (0 bloqueios), `ruff check .` 0, `mypy` Linux/win32 0 (405 arquivos), paridade Python↔TS 100 % (24+12 cenários) e `pytest` integrado (`210 passed, 3 skipped`, + downgrade `1 passed`); validações exclusivas de Windows registradas em `specs/backlog.md`.

## 0.33.5 (2026-12-07)
- Empacotamento (`D-156`, `f6fb46d`): restaura `dom_query` para `0.30.0` em `ui/src-tauri/Cargo.lock` (alterado por acidente para `0.32.0` nos bumps `0.30.0 → 0.31.0 → 0.32.0`), corrigindo a falha `cargo build --locked` no `gerar-exe.bat`, com teste de regressão em `tests/test_build_exe.py` (`30 passed`).

## 0.33.4 (2026-12-07)
- Empacotamento (`D-156`, `995001b`): passa `--locked` ao `cargo build` em `scripts/build_tauri.py` para não reescrever `ui/src-tauri/Cargo.lock` durante o build (evitando árvore `dirty` e conflito em `git pull`), com teste em `tests/test_build_exe.py` (`29 passed`).

## 0.33.3 (2026-12-07)
- Atribuição e reidentificação direta de vozes na exibição de transcrição (`CP12`, `8251c9c`):
  - Backend (`listener/pipeline/review.py`, `listener/service/meetings_api.py`): expõe `cluster_id` em `TranscriptRow` e em `GET /api/meetings/{id}/transcript`.
  - Interface (`ui/src/pages/meeting/TranscriptPanel.tsx`, `MeetingDetailContent.tsx`, `ui/src/components/InlineReviewPanel.tsx`): clique no nome da voz, botão de hover (**Atribuir nome** / **Alterar voz**, atualizado via `ref` sem re-render) e menu de botão direito abrem o `InlineReviewPanel` já focado no cluster da fala (seguindo `merged_into`) e com o seletor de pessoa aberto quando a voz está sem nome; renomeia no menu de contexto para **Cadastrar amostra deste trecho**.
  - Verificação (`0.33.3`): `ruff` 0, `mypy` win/linux 0, `tsc` 0, `vite build` (`4,89 s`), `probe.mjs bench 1f` (`25/0` commits), `flows f67` (`ok: true`, `events_sync` `1 GET/aba`), `flows f613` (`ok: true`) e `pytest` direcionado (`18 passed`).

## 0.33.2 (2026-12-07)
- Sincronização e atualização automática pós-confirmação de vozes (`F6.7`, `F6.12`) e bootstrap completo no `gerar-exe.bat` (`D-156`):
  - Backend (`listener/pipeline/review.py`, `listener/service/review_people_api.py`, `voice_health_api.py`):
    - `_propagate_to_merged` propaga `person_id` e `role_at_time` para segmentos de clusters já mesclados no alvo ao confirmar.
    - `auto_finish_if_complete` promove reuniões `processada` para `revisada` automaticamente ao zerar `pending_voices`, enfileira o índice FTS5/vetores sem atraso (`now=True`), libera atas/resumos adiados e publica `meetings.changed` + `people.changed` em todas as ações de revisão (confirmar pessoa existente ou nova, mesclar, ignorar).
  - Interface (`ui/src/pages/meeting/useMeetingData.ts`, `useMeetingActions.ts`, `MeetingDetailContent.tsx`, `useResource.ts`, `InlineReviewPanel.tsx`, `useReviewActions.ts`, `MeetingExportMenu.tsx`):
    - Elimina a corrida de supressão entre confirmações em sequência (`reloadAfterReview` sempre recarrega a reunião, limpa o cache do outro modo de transcrição via `evictResourceCache` e invalida `meetings`, `people` e `actions`; `reloadAfterMutation` usa `startedAt` para evitar eco sem descartar mutações rápidas).
    - `InlineReviewPanel` avança automaticamente para a próxima voz pendente após cada decisão; `MeetingExportMenu` assina `meetings.changed`/`people.changed` para atualizar `blocking_voices` em tempo real.
  - Empacotamento (`gerar-exe.bat`, `scripts/build_tauri.py`, `scripts/build_exe.py`):
    - `gerar-exe.bat` cria `.venv`, instala dependências Python (`windows.txt`, pacote editável, `build-windows.txt`) e front (`npm ci` em `ui\`) automaticamente quando ausentes ou fora do lock, pulando quando já instaladas.
    - `check_tauri_prereqs` valida `ui/node_modules`, `npm` e `cargo` antes de iniciar o PyInstaller.
  - Verificação (`0.33.2`): `ruff` 0, `mypy` win/linux 0, `tsc` 0, `vite build` 0 (`5,42 s`), `probe.mjs flows f67` (`ok: true`, `events_sync` `1 GET/aba`) e `pytest -p no:qt -q --tudo -n 2` (`1.417 passed, 11 skipped`).

## 0.33.1 (2026-12-07)
- Fila paralela durante gravação (`D-164`, ajusta `D-036` após remoção do ao vivo na `D-157`):
  - `pipeline.pause_on_record` passa a ter padrão `False` (`defaults.py` e `JobConfig`), permitindo que reuniões já
    gravadas sigam processando (worker pesado e vetores locais `e5-small`) em paralelo enquanto outra gravação está em
    curso, mantendo a opção editável em **Configurações -> Processamento**.
  - A lease `pipeline.paused_until` segue sempre gravada durante gravações (`queue_ops.write_lease`), e o worker pesado
    cai para prioridade de CPU `IDLE` já na largada (`_start_heartbeat` / `_follow_lease`, `yields_cpu_on_record`) mesmo
    rodando em paralelo, protegendo captura e chamada.
  - Corrige `queue_ops.launch_worker` (só retém o worker pesado gravando quando `pipeline.pause_on_record` está ligado),
    `settings_api` (aplicar/resetar a opção durante gravação renova a lease ou lança os workers pendentes na hora) e
    `JobRunner.respects_lease` (leitura ao vivo da configuração no worker).
  - Verificação (`0.33.1`): `ruff` 0, `mypy` win/linux 0 (`401` arquivos) e `pytest -p no:qt -q --tudo -n 2`
    (`1.414 passed, 11 skipped`).

## 0.33.0 (2026-12-03)
- `F6.13` (`D-163`, `U-228`): recorte de trecho e print da tela para compartilhar (zero migração de esquema):
  - Core (`listener/media/clip.py`): `extract_screen_frame` (`PNG`/`JPEG` via `extract_frame_bytes`, inclusive `mpeg4`
    legado), `clip_audio_plan` preservando pausas internas, `format_clip_quote` (citação U-029 em texto e HTML escapado
    + disponibilidade de tela sem importar `av`), `export_clip_bytes` (`500 ms..10 min`, WAV em memória via `blocks` +
    `gain_for`, MP3 e MP4 com tela ou só legendas `mov_text` em `TemporaryDirectory` limpo em `finally`, `CP9`),
    `clip_filename` preservando carimbo `-<t0>-<t1>` e zero PII no log.
  - Serviço (`listener/service/clip_api.py`, `router_sub.py`, `router.py`, `server.py`): rotas
    `GET /api/meetings/{id}/screen/frame`, `GET /api/meetings/{id}/clip/quote` e
    `POST /api/meetings/{id}/clip/export` com validação estrita (`bool`/`float`/`inf`/formato vazio -> HTTP 400),
    `Cache-Control: no-store`, `Content-Disposition: attachment` e `Access-Control-Expose-Headers`.
  - Interface (`ui/src/lib/clipboard.ts`, `ShareClipModal.tsx`, `MeetingScreenPanel.tsx`, `MeetingDocPanel.tsx`,
    `TranscriptPanel.tsx`, `MeetingDetailContent.tsx`): botão rápido **"Copiar print"** na aba **Tela**
    (`ClipboardItem` PNG com fallback automático para download, `AbortController` e `onRetry`) e modal **"Compartilhar
    trecho"** aberto pelo menu de contexto ou hover delegado da transcrição (`bench 1f` preservado em `25/0` commits)
    com prévia citada, miniatura da tela, **Ouvir trecho**, **Copiar texto**, **Copiar print**, **Exportar MP3/MP4**
    (sem timeout curto em `POST`, `F6.4`), `useDialogA11y` (`Tab`/`Shift+Tab`/`Esc` abortando ações em voo) e fluxo CDP
    `ui/bench/f613/share_clip.flow.mjs`.
  - Verificação (`0.33.0`): revisão independente em 2 rodadas (`revisor-etapa`: `pronto para validação`, 0 bloqueios /
    0 `corrigir`); `ruff`, `mypy` win/linux (`401` arquivos), `tsc`, `vite build` (`3,72 s`), matriz `probe.mjs`
    (`budget 270,86 KB <= 280`, `contrast 252/252`, `events`, `layout 1100`/`700`/`640`, `bench 1e/1f/1i/1j/1k`,
    `flows f66` a `f613`) e `pytest --tudo -n 4` (`1.412 passed, 11 skipped` em `64,99 s`).

## 0.32.0 (2026-12-03)
- `F6.9` (`D-162`, `U-226`, `U-227`): capítulos visuais da tela gravada e contexto visual na ata:
  - Banco e extrator (`listener/store/screen_chapters.py`, `media/screen_chapters.py`, migração `v15` + `_down_v15`):
    tabela `screen_chapters` (`ON DELETE CASCADE`) + índice `idx_screen_chapters_meeting` + `dictionary.DENIED`;
    extração em CPU pura por `MAD >= 0,065` em grade `96×54` (amostragem `2 s`, distância `>= 5 s`, teto `40`,
    miniaturas JPEG `<= 480 px`), pedaços corrompidos pulados sem PII no log e proteção contra corridas de exclusão
    intra e inter-processo (`meeting_lock` + guarda `SELECT 1 FROM meetings` + conferência de `screen.list_chunks`).
  - Ata visual (`listener/pipeline/minutes_visual.py`, `llm/jobconfig.py`, `llm/prompts/minutes.py`,
    `pipeline/llm_steps.py`, `llm_hierarchical.py`, `llm_requests.py`, `summary_gate.py`, `llm_request_state.py`):
    chaves `llm.minutes_visual` (`True`) e `llm.minutes_max_images` (`8`, `0..16`), `image_capable(STRONG)` em 1 SQL,
    seleção determinística priorizando marcadores (`±15 s`) e distribuição temporal, execução fora do event loop via
    `asyncio.to_thread` + `store.close_thread()` (`D-058`), suporte no passe único e no modo hierárquico (`map` com
    `ImagePart` + `reduce` com `visual_labels`), `payload_req` apenas com `img.describe()` (`CP9`), estimativa de
    `2.400` tokens/imagem, preservação byte a byte de `minutes/2.2` sem imagens e preservação de `include_screen` em
    `defer -> _trim -> release`, `_carry_requests` e `_enqueue_or_join`.
  - Serviço e interface (`listener/service/screen_chapters_api.py`, `meetings_api.py`, `router_sub.py`,
    `ScreenChaptersStrip.tsx`, `MeetingScreenPanel.tsx`, `MeetingDocPanel.tsx`, `useMeetingActions.ts`): rotas
    `/api/meetings/{id}/screen/chapters*` (`ETag`, `Cache-Control: no-store`, zero import de `av` em cache), faixa
    clicável `<nav>` de capítulos na aba **Tela** (`U-226`, `timeoutMs: 120_000`, zero re-render em `timeupdate`),
    toggle acessível *"Incluir telas (até N)"* na aba **Resumo & Ata** (`U-227`) e fluxo CDP
    `ui/bench/f69/screen_chapters.flow.mjs`.
  - Verificação (`0.32.0`): revisão independente (`revisor-etapa`: `pronto para validação`, 0 bloqueios / 0 `corrigir`);
    `ruff`, `mypy` win/linux (397 arquivos), `tsc`, `vite build` (`3,71 s`), `probe.mjs` (`flows f69`/`f68`, `bench 1f`
    `25/0`, `contrast 252/252`, `layout 1100`/`700`, `budget 270,83 KB <= 280`) e `pytest --tudo -n 4`
    (`1.406 passed, 11 skipped` em `66,49 s`).

## 0.31.0 (2026-12-03)
- `F6.11` (`D-161`, `U-225`): séries e projetos para reuniões recorrentes:
  - Banco e core (`listener/store/series.py`, `meetings.py`, `actions.py`, `rag.py`, migração `v14` + `_down_v14`):
    tabela `series`, `meetings.series_id ON DELETE SET NULL` e índice `idx_meetings_series`; `SeriesRepo` com
    unicidade case-insensitive PT-BR (`casefold()`), privacidade no log e invalidação do índice vetorial ao trocar ou
    excluir série; briefing, glossário local sem chamada paga de LLM, reconciliação de ações e coocorrência de pessoas
    priorizando reuniões da mesma série.
  - RAG e sandbox SQL (`listener/rag/filters.py`, `search.py`, `semantic.py`, `dictionary.py`, `agent.py`, `trace.py`):
    filtro `series_id` na busca híbrida (`FTS5` + vetores) e no agente **Perguntar à base**, visão `series`, colunas
    `reunioes.serie_id`/`serie`, `fingerprint` via `blake2b(8)` sem PII e replay de **Ver dados** preservando
    `trace.filtros`.
  - Serviço (`listener/service/series_api.py`, `meetings_list.py`, `meetings_api.py`, `copilot_api.py`,
    `search_queue_api.py`, `recording_setup.py`): CRUD `/api/series*` (HTTP `409` em duplicata e SSE `series.changed` +
    `meetings.changed`), extração de `meetings_list.py` mantendo `GET /api/meetings` em 9 SQL (`<= 20`) para 200
    reuniões, filtros `?series_id=` em reuniões/ações/busca/perguntas e `series_id` no início de gravação/briefing.
  - Interface (`ui/`): seletor + criação inline de série (`SeriesSelect`) no Pré-voo (pré-preenchendo só campos vazios)
    e no cabeçalho da reunião (inclusive janela avulsa `StandaloneMeeting`), filtros por série em **Reuniões**,
    **Ações** e **Perguntar à base** (`AskFiltersBar`, `AskSqlTrace`, `AskThreadsSidebar`, reduzindo `AskBasePage` para
    314 L); fluxo CDP `ui/bench/f611/series.flow.mjs`.
  - Verificação (`0.31.0`): revisão independente em 2 rodadas (`revisor-etapa`: `pronto para validação`, 0 bloqueios);
    `ruff`, `mypy` win/linux (390 arquivos), `tsc`, `vite build` (`3,08 s`), `probe.mjs` (`flows f611`/`1e`/`1g`/`f610`,
    `bench 1e`/`1i`/`1k`, `budget 270,83 KB <= 280`) e `pytest --tudo -n 4` (`1.392 passed, 11 skipped` em `65,74 s`).

## 0.30.0 (2026-12-03)
- `F6.10` (`D-160`, `U-224`): modelos de ata por tipo de reunião:
  - Core e banco (`listener/llm/minutes_templates.py`, `prompts/minutes.py`, `pipeline/llm_steps.py`,
    `llm_hierarchical.py`, migração `v13` + `_down_v13`): cinco modelos embutidos editáveis (*Padrão*, *1:1*,
    *Alinhamento técnico*, *Cliente / Comercial*, *Entrevista*), instrução customizável em `settings`
    (`minutes_template.<id>`, `<= 1.500` chars, mascarada no log via `prompt_settings.shown`), preservação byte a byte
    de `minutes/2.2` quando `padrao`, composição com `minutes.memo` no passe único e no modo hierárquico, versionamento
    `+tpl:<id>` e `data_json["_template"]`.
  - Serviço (`listener/service/minutes_templates_api.py`, `meetings_api.py`, `recording_setup.py`): rotas
    `GET/PUT/POST /api/minutes-templates*`, `PATCH /api/meetings/{id}` (`minutes_template`),
    `POST /api/meetings/{id}/generate` (`template`) e `POST /api/recording/start` (`minutes_template`).
  - Interface (`ui/`): seletor **Modelo de ata** (`MinutesTemplateSelect`) no Pré-voo e na aba **Resumo & Ata** junto
    de **Gerar de novo** e do selo `Modelo: <nome>`; editor com restauração em **Configurações -> Prompts -> Ata e
    ações** (`MinutesTemplatesCard`); fluxo CDP `ui/bench/f610/minutes_templates.flow.mjs`.
  - Verificação (`0.30.0`): revisão independente em 2 rodadas (`revisor-etapa`: `pronto para validação`, 0 bloqueios);
    `ruff`, `mypy` win/linux (385 arquivos), `tsc`, `vite build` (`2,96 s`), `probe.mjs` (`flows f610`, `bench 1i/1k`,
    `contrast 252/252`, `layout 1100/700`, `budget 270,83 KB <= 280`) e `pytest --tudo -n 4`
    (`1.385 passed, 11 skipped` em `61,65 s`).

## 0.29.0 (2026-12-03)
- `F6.12` (`D-159`, `U-222`, `U-223`): re-identificação retroativa de vozes e alerta de referência ruim:
  - Core (`listener/pipeline/voice_reid.py`, `voice_health.py`): varredura retroativa em CPU pura sobre embeddings já
    salvos no SQLite (sem re-rodar pyannote), atualização de sugestões pendentes sob guarda SQL atômica (`CP3`/`CP11`),
    confirmação explícita em lote liberando atas adiadas `Mode.NAMES`, diagnóstico de amostras suspeitas (cosseno médio
    *leave-one-out*, limiar relativo `>= 3` e colisão entre perfis) e invalidação não-destrutiva (`source='invalidado'`
    + `revisions`).
  - Serviço (`listener/service/voice_health_api.py`, `router_sub.py`, `review_people_api.py`): rotas
    `/api/people/retroactive*`, `/api/people/voice-health` (preservando `<= 5` SQL em `GET /api/people`) e
    `/api/people/{pid}/samples/{eid}/invalidate`; unificação de `/api/people/unknown` em `list_unknown_groups` e
    exposição de `voice_ranking`/`learn_hint` na revisão inline; extração de `router_sub.py` (`router.py` em 333 L).
  - Interface (`ui/`): modal **Reaplicar vozes** (`RetroactiveVoiceModal`), selo clicável de amostras suspeitas em
    `PeopleList`, motivo + botão **Invalidar** em `SplitProfileModal` e chips *"Mais parecidas pela voz"* no
    `PickerSubPanel`; fluxo CDP `ui/bench/f612/voice_health.flow.mjs` registrado no `probe.mjs`.

## 0.28.0 (2026-12-03)
- `F6.8` (`D-158`): reprodução sincronizada da tela gravada (`F5.27`) diretamente na página da reunião:
  - Serviço local (`listener/service/`): novas rotas autenticadas `GET /api/meetings/{id}/screen/chunks` (metadados
    ordenados no relógio `[0, duration_ms)` compartilhado com `/audio`, sem carregar BLOBs) e
    `GET /api/meetings/{id}/screen/chunks/{idx}` (MP4 fragmentado direto do SQLite com `Range` 206/416, `ETag` e
    `Cache-Control: no-store` por `CP9`, sem importar PyAV); `GET /api/meetings/{id}` verifica os pedaços existentes no
    SQLite para `has_screen`, limpando imediatamente após `DELETE /screen`.
  - Interface (`ui/`): nova aba **Tela** em `MeetingDocPanel` (visível apenas em reuniões com tela gravada), painel
    `MeetingScreenPanel` + hook `useScreenPlayback` com busca binária `O(log n)` sincronizados a `PlayerDock` (play,
    pausa, velocidade, scrubber e cliques na transcrição via `playerTimeStore` sem impactar os `25/0` commits de
    `TranscriptPanel`), botão **Tela cheia** nativo, atalhos **Trecho anterior** / **Próximo trecho** em intervalos sem
    tela, renovação em `resync` e aviso para codec `mpeg4` legado; `PlayerSpeedSelector.tsx` extraído de
    `PlayerDock.tsx` (348 L).
- Correção de troca de fone na gravação ativa, na ilha e no player (`F6.6`, `D-067`, `f51e619`):
  - Lista de dispositivos atualizada em tempo real via `devices.changed` (`DeviceLivenessTracker` e
    `IdleDeviceWatcher`), troca funcional de microfone/saída em `ActiveRecordingView` e `IslandPanels`, preservação de
    `mic_device=None` em `follow` e troca real de saída no `PlayerDock` (`AudioOutputMenu` + `audioOutput.ts` com
    `setSinkId`/soft-reload) e nos 4 previews de voz.
- Verificação e qualidade (`0.28.0`): revisão independente em 2 rodadas (`revisor-etapa`: `pronto para validação`, 0
  bloqueios); `ruff`, `mypy` win/linux (375 arquivos), `tsc`, `vite build` (`3,60 s`), `probe.mjs all` 100 % verde
  (`budget: 270,83 KB <= 280`, `contrast: 252/252`, `events: 1 SSE`, 3 layouts, 8 benches incl. `1f` `25/0`, 9 flows
  incl. `f68`) e `pytest -p no:qt -q --tudo -n 4 --dist loadgroup` (`1.370 passed, 11 skipped` em `62,23 s`).

## 0.27.0 (2026-12-03)
- Remoção completa de **Legenda ao vivo**, **Resumo parcial ao vivo** e **Sugestões ao vivo do que falar** (`D-157`):
  - Core e serviço (`listener/`): removidos `listener/live/` (9 módulos), `partial_task.py`, `suggest_*.py`, prompts
    `partial`/`suggest`/`suggest_memo`, `LiveController`, `SuggestController`, `screen_capture.py`, repositórios Python
    `captions`/`suggestions`, busca de janela (`meeting_window`/`active_monitor`) em `Win32Screen`, atalhos
    `suggest`/`suggest_screen`, chaves `live.*`/`suggest.*` e rotas `/api/live`, `/api/recording/{partial,suggest*}` e
    `/api/meetings/{id}/suggestions`.
  - Interface e casca Tauri (`ui/`, `ui/src-tauri/`): removidos o overlay `drawer`, `LiveDrawerOverlay`,
    `SuggestControls`, `SuggestTabPanel`, aba de sugestões na reunião, categoria `Ao vivo & Sugestões` nas
    Configurações, controles ao vivo no pré-voo e referências nos benchmarks/sondas.
  - Funcionalidades preservadas 100 % intactas: esquema SQLite v12 sem `DROP TABLE` (`CP3`, cascata/desvínculo mantidos
    para bancos existentes), preparo da busca local `e5-small` via `python -m listener --prepare-rag [--db DIR]` com log
    dedicado (`*-prepare.log`), gravação de tela (`F5.27`, `--screen`, `MonitorPickerCard`), briefing pré-reunião +
    `meetings.goal` + `POST /api/recording/goal` + reconciliação de ações (`F6.1`), aprendizado de estilo da ata
    (`F6.2`, `minutes.memo`, `CorrectedTermsCard`) e Ilha de gravação / `toast` / `call-prompt`.
  - Suíte, revisão e sondas: removidos `scripts/perf/{m_live,m_priority,replay}.py`, `tests/fake_live.py` e 14 arquivos
    de testes exclusivos, migrando toda a cobertura core (`test_taps.py`, `test_llm_cost_budget.py`,
    `test_frozen_mode.py`, `test_adapters.py`, `test_store_v9.py`, `test_service_api.py`, `test_local_prepare.py`,
    `test_screen_win32.py`); revisado por `revisor-etapa` (`pronto para validação`, 0 bloqueios); `ruff`, `mypy`
    win/linux (374 arquivos), `tsc`, `vite build`, `probe.mjs all` (`budget: 270,14 KB`, `contrast: 252/252`,
    `events: 1 SSE`, 3 layouts, 8 benches, 8 flows) e `pytest -p no:qt -q --tudo -n 4 --dist loadgroup`
    (`1.363 passed, 11 skipped`, 0 falhas).

## 0.26.0 (2026-12-03)
- `F6` — Lote W3 (`D-153`, `D-155`): remoção completa do PySide6 e de `listener/ui/`.
  - Core e dependências: removidos `listener/ui/` (187 arquivos), `PySide6`, `shiboken6` e `pytest-qt` de
    `pyproject.toml` e `requirements/windows.txt`; `listener/__main__.py` manteve todos os subcomandos (`--service`,
    `--worker`, `--live`, `--screen`, `--hf-check`, `--selftest`, `--check`, `--downgrade`) e devolve código `2` com
    orientação amigável quando chamado sem subcomando; removidos `PySide6` de `listener/about.py` (`CREDITS`,
    `support_info`), `listener/log.py` (`log_versions`), `ui_style` de `listener/platform/` e a guarda do app legado em
    `listener/service/recovery.py` (invariante da F6.5).
  - Empacotamento e sondas: removidos 13 scripts exclusivos de PySide6; `performance_mask()` e `pin_p_cores()` movidos
    para `scripts/perf/common.py`; `scripts/build_exe.py` usa `ui/src-tauri/icons/icon.ico`, remove `listener.ui.icons`
    e `PySide6` e exclui explicitamente `PySide6`/`shiboken6`; `scripts/exe_probe.py` remove `qt()` e adiciona a guarda
    `pyside6_in_build`; `scripts/probe_f527.py --encode` passa a desenhar os slides sintéticos com Pillow.
  - Suíte de testes e docs: removidos 69 arquivos de testes/cenários exclusivos de Qt e limpos/migrados 68 arquivos
    mistos preservando 100 % da cobertura core (`listener.detect.*`, `listener.media.*` com Pillow,
    `listener.service.*`, `tests/test_audio_source.py`); suíte completa verificada com `pytest -p no:qt -q --tudo -n 4
    --dist loadgroup` (`1.515 passed, 12 skipped` em 64 s), `ruff` e `mypy` (Windows e Linux, 413 arquivos) zerados e
    documentação alinhada ao código (`D-109`).

  - Limpeza e otimização do build (`D-156`): removidos scripts descartáveis de medição (`scripts/medir.py`,
    `scripts/live_probe.py`) e pasta vazia `.claude/`; `gerar-exe.bat` pula `pip install` quando o lock
    `requirements/build-windows.txt` já está satisfeito e repassa flags (`--clean`, `--low-priority`);
    `scripts/build_exe.py` passa a compilar PyInstaller e casca Tauri v2 em paralelo, usar cache incremental e cache de
    `CLOSURE_PROBE` (`build/exe/metadata-cache.json`, invalidado automaticamente ao mudar lock/módulos ou com
    `--clean`), excluir toolkits GUI/ferramentas dev não usados (`tkinter`, `PyQt5/6`, `pytest`, `mypy`, `ruff`),
    desligar EcoQoS por padrão (evitando queda para E-cores em CPUs híbridas), compactar o `--zip` em nível 3 sem
    recomprimir extensões já comprimidas (~1,9× mais rápido) e `Cargo.toml` adiciona `strip = "symbols"` em release;
    `scripts/build_tauri.py` protege a leitura de metadata do PyInstaller em `write_build_info`, zerando as 4 falhas de
    ambiente em máquinas dev sem PyInstaller (`1.523 passed, 0 failed`).

## 0.25.0 (2026-12-03)
- `F6.7` (`D-153`, `D-154`, `U-220`, `U-221`): Workspace confiável (erro que aparece, edição que se espalha, rascunho
  que fica, modo estreito, teclado e transcrição longa).
  - Erros explícitos (`U-220`, `ui/src/lib/actionError.ts`, `UiToastHost.tsx`, `useMeetingActions.ts`, overlays e
    shell): nenhuma ação do usuário falha calada; alertas com `"Não foi possível <ação>"`, motivo curto e `"Tentar de
    novo"` em `InlineError`, na ilha (`IslandActionError`), no drawer e em `toast`, preservando rascunhos e revertendo
    otimismos em falha (`CP3`).
  - Sincronização entre janelas (`listener/service/meetings_api.py`, `review_people_api.py`, `copilot_api.py`,
    `ui/src/pages/meeting/useMeetingData.ts`, `StandaloneMeeting.tsx`): todas as edições de reunião, revisão de voz e
    reconciliação publicam `meetings.changed {meeting_id}`; exclusão de outra reunião não recarrega a aberta;
    coalescência leading-edge (`queueMicrotask` + cooldown 500 ms) com supressão de eco garante 1 GET por janela em
    <= 1 s.
  - Rascunhos persistentes (`CP8`, `U-221`, `useSettingsDraft.ts`, `SettingsPage.tsx`, `KeysSection.tsx`,
    `preflightDraft.ts`): recargas nas Configurações preservam campos alterados, `"Salvar"` envia apenas chaves
    modificadas (sem `hf_token` intocado), `onBlur` de provedor sem edição não dispara `PUT`, ponto discreto `U-221`
    marca seções não salvas e o Pré-voo mantém o rascunho em memória ao trocar de seção.
  - Modo estreito, teclado e revisão (`MeetingDetailContent.tsx`, `MeetingHeader.tsx`, `PlayerDock.tsx`, `keyboard.ts`,
    `EnrollRangeModal.tsx`, `SplitProfileModal.tsx`, `InlineReviewPanel.tsx`): callback ref corrige o empilhamento
    `< 760 px` (`U-209`) e player compacto sem corte; modais com `role="dialog"`, foco preso em `Tab`/`Shift+Tab` sem
    roubo em re-renders do pai e `Esc` sem salvar; scrubber com setas/`PageUp`/`PageDown`/`Home`/`End`; apenas `"É X"`
    como botão primário na revisão.
  - Transcrição longa (`CP14`, `playerTimeStore.ts`, `useVirtualRows.ts`, `TranscriptPanel.tsx`): virtualização própria
    por índice com prefix-sum `Float64Array`, busca binária `O(log n)` e âncora de rolagem; montagem de 3.000 falas cai
    de `161 ms` para mediana de `22,6 ms` em 7 rodadas (`timeupdate` `0,2 ms`, `25/0` commits), com rolagem monotônica
    provada em 300 falas de 1 a 6 linhas.
  - Sondas e testes: `tests/test_service_meeting_events.py`, `ui/bench/f67/` (5 fluxos CDP) e `probe.mjs all` 100 %
    verde (incluindo `layout 700x800` e `bench 1f`).

## 0.24.0 (2026-12-03)
- `F6.6` (`D-144`, `D-148` a `D-152`, `U-219`): aparelhos no serviço local e reabertura automática de canais.
  - Vida dos canais (`listener/service/device_liveness.py`): laço de 1 s por gravação chamando
    `Recorder.check_devices()` na thread dos aparelhos, expondo `lost_channels` em `/api/recording/state` e publicando
    o evento SSE `recording.device` (`channel`, `kind`, `endpoint_id`, sem nome do aparelho).
  - Thread dos aparelhos (`listener/service/device_queue.py`, `server.py`, `devices_api.py`, `runtime.py`): a thread
    principal do `--service` roda `DeviceQueue.run_forever()` (acordando a cada <= 200 ms), enquanto o servidor HTTP
    atende na thread `service-http`; prazos de 3 s para leitura e 10 s para troca/início, com HTTP 503 e descarte de
    pedidos vencidos. Pausa, mudo, marcador e salvamento da parada (`SAVING`/`Recorder.stop()`) ficam fora da fila.
  - Robustez e correções da calibração (`D-151`, `D-152`): `test_mic_and_echo` executa `sleep` e eco fora da
    `device_queue` sob `_MicTestLease` (sem 503 em `GET /api/devices` concorrente e sem vazamento de handles em timeout
    in-flight); `keep_awake(False)` roda na thread da `device_queue` via `DeviceQueue.post(..., wait_s=0.2)` (evitando
    vazamento de `ES_SYSTEM_REQUIRED` no Windows); `server._send_stream` não escreve 503 após `end_headers()`; corridas
    em `DeviceQueue.start_background()` e `call()`/`stop()` fechadas com sintaxe genérica PEP 695 (CP17).
  - Ilha e listas vivas (`ui/src/overlays/`, `ui/src/state/recording.ts`): alerta `U-219` para canal L/R desconectado
    na ilha e repetido via `toast` apenas com a ilha recolhida; seletores de microfone e saída atualizados ao abrir o
    painel gravando; isolamento do `EventSource` no bench `1H.2`.
  - Sondas e testes: `scripts/probe_f66.py`, `ui/bench/f66/`, `tests/test_service_device_liveness.py`,
    `tests/test_service_device_queue.py` e `tests/test_service_device_queue_edges.py`; documentação sincronizada ao
    código (`ARCHITECTURE.md`, `README.md`, `specs/dados.md`, `specs/llm-contrato.md`, `D-109`).

## 0.23.0 (2026-12-02)
- `F6.5` (`D-140` a `D-147`): queda e retomada do serviço.
  - Partida: o serviço pega uma trava por pasta de banco antes de abrir o banco (o segundo sai com o código 75)
    e, antes do primeiro pedido, marca como `interrompida` a reunião que ficou `gravando` ou `pausada`, limpa a
    lease da fila e a enfileira. O aviso U-217 espera a primeira janela.
  - Casca: uma vigia relança o serviço que cai (o primeiro em até 2 s, até 3 por sessão, com 5 s entre eles); o
    código 75 não é relançado, e "Tentar de novo" pede um relançamento novo. A casca passa o próprio pid, e o
    serviço salva a gravação e sai quando ela morre.
  - Parada: a casca espera 30 s; o serviço espera até 25 s um salvamento em curso, com aviso no log aos 10 s.
  - Workspace: a conexão vem só da casca e cai numa falha de rede, num 401 ou na queda do SSE, que tenta de novo
    em 1 s e depois a cada 2 s; a faixa "Reconectando ao serviço…" (U-218) no Workspace e na ilha; os avisos não
    se perdem nem se repetem entre processos; o player refaz a URL do áudio na volta.
  - Medido no Windows: o serviço morto volta a responder em até 1,3 s e a janela religa em até 1,4 s; com a casca
    derrubada, o serviço sai em 0,4 s e a mesma pasta abre de novo.
  - Sondas: `tauri_probe.py --recovery` e o fluxo `ui/bench/f65/`.

## 0.22.2 (2026-12-01)
- `F6.4` (`D-134` a `D-139`): acabamento para o Gate G6.
  - Workspace: o prazo de 15 s do cliente vale só para leitura (`GET`, `HEAD`); as escritas (chat, ata, exportação,
    backup, exclusão, gravação) não têm prazo do cliente e terminam pela resposta do serviço. Saem as 22 marcas de
    prazo nulo espalhadas pelas telas.
  - Tela de conexão: o endereço e o token digitados sobrevivem às tentativas automáticas de 2 s.
  - Pré-voo: "Legenda ao vivo", "Resumo parcial" e "Sugestões ao vivo" nascem dos valores salvos nas Configurações,
    sem desfazer o que o usuário já mexeu na tela.
  - Sondas: `ui_probe.py` mede memória e GIL no Windows; `probe.mjs` sobe o serviço com a fila parada, encerra só o
    que lançou e falha se sobrar worker ou pasta; fluxos novos (`ui/bench/f64/`) para o prazo, a tela de conexão e o
    Pré-voo; `tauri_probe.py` desliga o aviso de reunião no banco temporário, que inflava a RAM medida.
  - Testes: quatro testes de serviço instáveis sob carga passam a esperar por evento, não por tempo.
  - Casca medida na mesma sessão contra a `0.21.0`: abertura a frio sem regressão; a transparência da janela
    principal (Mica) custa cerca de 15 MB parada e fica (`D-139`).

## 0.22.1 (2026-12-01)
- Correções da revisão independente da `F6.3` no Windows 11 (`D-132`):
  - `ui/src/api/client.ts`: `apiRequest` aceita `timeoutMs` (`NO_TIMEOUT`); as chamadas que esperam LLM, rede ou disco
    (chat da reunião, perguntar à base, glossário do Pré-voo, testar conexão, backup, iniciar/parar gravação,
    sugestões, exportação .docx, cadastro e separação de voz, concluir revisão e excluir reunião ou tela) voltam a não ter prazo no cliente, como antes da 0.22.0. O corte aos 15 s mostrava
    erro enquanto o serviço terminava, gravava e cobrava a resposta.
  - Janela `toast` (destruída ao esconder desde a 0.22.0): o serviço guarda os avisos dos últimos 6 s com `id`
    (`GET /api/toasts/recent`), e o overlay os busca ao nascer, sem repetir os do SSE; o cartão pós-gravação fechado não
    volta a cada aviso novo.
  - `/api/meetings`: `pending_voices` não conta o cluster do canal L do usuário (rótulo `L`, como o runner e a revisão).
  - Reunião aberta remonta por reunião (`key`): um seek da reunião anterior não toca sozinho na seguinte.
  - SSE entre janelas: a líder repassa o evento às outras antes do despacho local, e cada handler roda isolado
    (`console.error`), sem sumir com o evento.
  - Miniaturas, prévias e downloads saem com `Cache-Control: no-store` (nada no cache em disco do WebView2, CP9).
  - Configurações: "Restaurar padrão" numa seção sem itens não restaura mais todas as configurações.
  - Pré-voo: "Tentar de novo" usa os campos atuais, não os do momento do erro.
  - Sondas do front (`probe.mjs`) rodam no Windows (nome longo da pasta temporária, limpeza tolerante a EPERM).

## 0.22.0 (2026-11-30)
- `F6.3` (`D-128`, `D-129`, `D-131`, `U-206` a `U-216`): fluidez de ponta a ponta e acabamento Fluent/Mica do Workspace moderno.
- Serviço local (`listener/service/`):
  - Inicialização assíncrona (`serve_forever` antes de `rt.start_background()`), cabeçalho `Access-Control-Max-Age: 7200` e rota de diagnóstico `GET /api/debug/stats`.
  - Protocolo `StreamBody` (`Accept-Ranges`, `Range` 206/416, `If-Range`, `ETag`) em `/api/meetings/{id}/audio` com geração por janelas de 60 s + LRU em memória, e `/waveform` incremental em memória (adiado durante gravação ativa).
  - Consultas agregadas em `/api/people` (<= 5 instruções) e `/api/meetings` (<= 20 instruções), import sob demanda de `scipy.optimize` em `pipeline/profiles.py`, snapshot da gravação com últimas 80 legendas e miniaturas de sugestão por URL (`/api/live/suggestions/{id}/thumb`).
  - `queue.progress` separado de `queue.changed`, `people.changed` nas operações de pessoa, `meeting_id` em `meetings.changed`, detecção rápida de socket SSE morto e novas preferências `ui.meeting_split` (`0.58`) e `ui.sidebar_collapsed` (`false`).
- Casca Tauri v2 (`ui/src-tauri/`): comandos async com cache de ícone na bandeja e cache de monitores, destruição ao ocultar `toast`/`call-prompt`, transparência Mica real com tema na barra de título (`set_window_theme`) e exibição após `main_ready` sem flash branco.
- Frontend (`ui/`):
  - SSE único entre janelas via Web Locks + `BroadcastChannel` (`resync` na reconexão e fallback por visibilidade), `apiRequest` com abort/15 s, `useResource` com cache stale-while-revalidate, store de gravação (`useSyncExternalStore`) isolando `recording.tick` e coalescência SSE em 500 ms.
  - Overlays isolados em `overlay.html` (~268 KB max vs ~458 KB antes), tema nos overlays, relógio/medidores sem re-render e `U-212`.
  - Grade de 4 px (`1 rem = 16 px`, `body 14 px`), escala Fluent de 6 degraus, contraste WCAG AA nos dois temas (`0` falhas em 252 pares), primitivos (`Skeleton`, `InlineError`, `ListRow`, `SplitPane`), URL em hash (`#/reunioes/<id>`), Split View arrastável, lista de reuniões agrupada com filtros sem texto, Pré-voo com rodapé fixo, revisão/configurações modulares sem jargão (`U-206` a `U-216`) e sondas `scripts/ui_seed.py`, `scripts/ui_probe.py` e `ui/scripts/probe.mjs`.

## 0.21.1 (2026-11-30)
- Correções antecipadas da `F6.3` (`D-128`, `D-129`):
  - `listener/service/server.py`, `router.py`, `lifecycle.py`: fecha a conexão SQLite da thread HTTP ao encerrar cada
    conexão TCP (`0A.1`), desliga algoritmo de Nagle via `disable_nagle_algorithm = True` (`0A.2`) e adiciona rota
    `POST /api/app/shutdown` para encerrar gravação ativa salvando o pedaço aberto e enfileirando a reunião (`0A.4`, `CP3`).
  - `ui/src-tauri/src/sidecar.rs`, `lib.rs`: parada graciosa via `POST /api/app/shutdown` com espera de até 12 s antes
    de matar o sidecar e prazo de 15 s no handshake (`1D.1`, `1D.2`).
  - `ui/src/pages/PreflightPage.tsx`: polling de `/api/devices` apenas fora de gravação e com janela visível,
    correção da closure stale de `monitorKey` (`1I.1`), e legenda ao vivo desligada por padrão (`D-129`, também em
    `listener/config/defaults.py`).

## 0.21.0 (2026-11-27)
- F6 (`D-126`, `U-196` a `U-205`): redesenho completo da interface e telas completas sobre serviço local Python
  (`listener/service/`, HTTP JSON + SSE em `127.0.0.1` com token efêmero por sessão, entrada
  `python -m listener --service`), integrado sobre a base `0.20.0` (mantendo F5.28, F6 PySide6, F6.1 e F6.2).
- Novo Workspace principal único em React + TypeScript + Tailwind (`ui/`) com sidebar colapsável, Command Palette
  (`Ctrl+K`), Pré-voo fluido, Reuniões em Split View com revisão de falantes inline e player dock com waveform e
  velocidade (`1× / 1,25× / 1,5× / 2×`), Ações abertas, Perguntar à base com "Ver dados" inline, Pessoas & Vozes
  (mesclar perfis e caixa de vozes desconhecidas `U-007`), Atividade & Custos, Configurações totais (CP8) com busca,
  seletor de tema (Claro/Escuro/Sistema) e indicador de tamanho do banco + backup (`U-010`).
- Ilha flutuante de gravação + Drawer ao vivo unificado (Legendas em chat, Sugestões ao vivo e Resumo parcial) e casca
  nativa Tauri v2 (`ui/src-tauri/`) com Mica, bandeja e overlays `WDA_EXCLUDEFROMCAPTURE` + `WS_EX_NOACTIVATE`, mais
  sonda de go/no-go (`scripts/tauri_probe.py`) e empacotamento integrado em pasta via `scripts/build_exe.py`
  (`listener-meet.exe` Tauri v2 + sidecar `listener-meet-core.exe` em PyInstaller `--onedir` e `.zip`). PySide6
  (`listener/ui/`) mantido intacto até a validação contínua do pacote (Gate G6).

## 0.20.0 (2026-11-22)

- **Ciclo de aprendizado contínuo da ata (`F6.2`, `U-195`)**:
  - `listener/llm/feedback_learn.py` + `prompts/minutes_memo.py` (`minutes_memo/1.0`, `LlmTask.MINUTES_MEMO`): coleta
    pares `(antes, depois)` das revisões humanas na ata, títulos editados (`recent_title_examples`) e ações
    descartadas (`recent_discarded_actions`) para atualizar o memorando `minutes.memo` automaticamente a partir de 3
    edições (`minutes.learn`, ligado por padrão).
  - Prompts `minutes/2.2` e `title/2.1` (normal e hierárquico) recebem `minutes.memo`, exemplos recentes de título e
    ações descartadas; `Prompts -> Ata` exibe `MemoBox` para editar/limpar o memorando e `TermsBox` com termos técnicos
    corrigidos e promoção para `pipeline.glossary` em 1 clique sem sobrescrita ao salvar (`U-195`, `CP3`).
- **Segunda opinião por áudio e grafo de co-participação (`F6.2`, `CP11`)**:
  - `listener/pipeline/identify_audio.py`: quando `llm.audio_second_opinion` está ligado e o modelo `strong` efetivo tem
    `Capability.AUDIO_IN`, anexa trechos WAV 16 kHz (2–8 s, até 6 clips por lote) apenas de clusters `ambíguo` ou
    `sem_nome`, com validação de evidência contra `audio_labels` em `check_identify` (`identify/2.1`) e fallback
    transparente para texto em provedores sem áudio (`CP2`).
  - `listener/pipeline/cooccurrence.py`: ordena os candidatos esperados (até `DEFAULT_CAP = 40`) pela frequência de
    co-participação com os âncoras da reunião, excluindo pessoas com `is_me=1` da expansão do grafo.
- **Métrica de identidade no `--check` (`G3`)**:
  - `listener/pipeline/report.py` e `listener/__main__.py`: blocos `identity` por reunião e geral no JSON do `--check`
    com contagem e taxas por `decision_source` (linhas legadas `status='auto' AND decision_source IS NULL` contam como
    `"auto"`).

## 0.19.0 (2026-11-22)
- F6.1: copiloto com memória contínua. Micro-RAG local em FTS5 nas sugestões ao vivo (sem rede/custo, até 3 trechos
  `[R<id> dd/mm/aaaa]` de reuniões anteriores); dossiê vivo atualizado ao reconhecer falantes durante a chamada,
  enriquecido com decisões e pendências recentes (sem `email`/`notes`, `D-057`); `"Me situar"` com amostragem
  distribuída desde o início sem buraco quando não há resumo parcial. Briefing pré-reunião local no `WarmupPane`
  (`U-192`) com ações atrasadas/abertas e `"Sugerir objetivo"` em 1 clique + glossário histórico dos participantes.
  Resumos de tela (`screen_summary`) injetados na ata (com filtro por bloco no modo hierárquico); reconciliação de
  ações abertas entre reuniões (`U-193`) com confirmação explícita em 1 clique (`CP3`); aviso de queda lexical
  (`hybrid=False`) e orientação semântica no agente "Perguntar à base" (`U-194`).

## 0.18.0 (2026-11-22)
- F6: telas completas e UX de fábrica. Janela principal unificada (`MainWindow`) com navegação lateral Fluent (`Gravar`,
  `Histórico`, `Perfis`, `Configurações`) e indicador vivo da fila (`U-191`); `WarmupPane` rolável com rodapé `"Gravar"`
  fixo a 150 % DPI, grade 2×2 no ao vivo e fluxos sem bloqueio modal (`WarmupDialog` fora da captura e `SummaryDialog`).
  Gerenciamento completo de perfis de voz (`ProfilesPage`): cartão `"Você"`, amostras tocáveis, cadastro por trecho
  livre (`EMBED_RANGE`), mesclar, separar, apagar escolhendo manter ou remover nomes nas reuniões antigas e caixa
  `"Vozes desconhecidas"` agrupadas por similaridade (`U-007`). Reunião aberta unificada com aba `"Vozes"` (`U-188`),
  player com scrubber clicável e velocidade `1x`–`2x` em CPU (`U-189`) e busca local `Ctrl+F` (`U-190`). Configurações
  totais (`CP8`) com `SettingsPane`, captura de atalhos, presets editáveis, glossário multilinha, restaurar padrões,
  tema claro/escuro/sistema em tempo real (`U-014`), projeção/backup online/mover banco (`U-010`), `db-location.json`
  atômico e app de reunião preferido no assistente (`U-013`).

## 0.17.0 (2026-11-22)
- F5.28: correções cirúrgicas, fluidez e performance. Ata, resumo, título e chat passam a ler o texto revisado pela IA
  (`text_llm`); cache OpenAI corrigido na mensagem de contexto; mapas hierárquicos em paralelo com filtro de marcadores
  e sobreposição de 6 falas; sessão única no agente "Perguntar à base" e na transcrição por LLM. Revisão de vozes sem
  travas (cache de referências fora da transação, p95 < 20 ms com 100 perfis), fila por `data_version`, partida sem
  `orphan_report` síncrono, handoff antecipado para o worker leve e `--live` sem anexo de áudio. `MarkerPopup` fora da
  captura e dentro do monitor; guarda de edição não salva (`U-185`), acesso direto a "Me situar" (`U-186`), bloco
  "Direcionar" e vista "Parcial" na bandeja (`U-187`), streaming incremental nos chats e pré-import do SDK ao gravar.
  Exportação em passe único de FLAC e multi-thread offline no MP4; paralelismo granular na suíte `pytest`.

## 0.16.0 (2026-11-21)
- F5.27: gravar a tela da reunião. No "Antes de gravar", "Gravar a tela" escolhe o monitor com uma prévia; um processo
  próprio grava 1 quadro por segundo (até 5) no relógio do áudio, em pedaços no SQLite; o widget mostra e troca o
  monitor. O "Salvar vídeo com legendas…" de uma reunião com tela sai em 1920 × 1080, com a tela em cima e a legenda
  embaixo; "Apagar a tela desta reunião" libera o disco sem perder o áudio. Esquema v12.
- F5.26: o vídeo com legendas só sai com as vozes decididas ("Revisar falantes…"); um diálogo escolhe o texto
  revisado pela IA ou o original e oferece gerar a revisão; a legenda também vai como faixa de texto no MP4.

## 0.15.0 (2026-11-15)
- F5.25: "Outra pessoa" com busca na revisão de vozes. Filtra por nome, cargo e empresa a cada tecla, sem acento;
  mostra a nota da voz em percentual em toda linha; a lista vem em seções ("Pela voz", "Esperadas nesta reunião",
  "Todas"); um erro de digitação traz nomes parecidos; sem ninguém, "Nova pessoa" abre a ficha com o nome digitado.
  O cartão da voz diz "similaridade 70 %, margem 3 pontos".

## 0.14.0 (2026-11-08)
- F5.21: a tela nas sugestões ao vivo. O print da janela da reunião (ou de um monitor) vai junto com as legendas, a
  pedido; a miniatura aparece no chat da bandeja de legendas e na aba "Sugestões" da reunião.

## 0.13.0 (2026-11-08)
- F5.20: sugestões ao vivo do que falar, com avaliação por opção ("Boa", "Ruim", "Usei"), o modo "Me situar", o
  objetivo da reunião e o memorando do que o usuário prefere.

## 0.12.0 (2026-11-07)
- F5.19: "Salvar áudio…" (MP3, FLAC ou WAV) e "Salvar vídeo com legendas…" (MP4) na reunião aberta.

## 0.11.0 (2026-11-07)
- F5.18: performance. O processamento pesado cede a CPU em segundos durante uma gravação; a diarização roda o tronco
  do modelo de voz uma vez por trecho; o eco do microfone sai da transcrição; a busca e a fila ficaram mais leves.
- Vigia de travamentos na suíte de testes (`tests/hang_guard.py`).

## 0.10.0 (2026-11-06)
- F5.17: bandeja de legendas, o ao vivo como chat numa janela própria, fora da captura de tela.

## 0.9.0 (2026-11-05)
- F5.16: sem o token do Hugging Face, a reunião sai transcrita, sem a identificação de quem falou.
- Confirmações destrutivas abrem com o "Não" no Enter; a pasta do banco saiu do log.

## 0.8.0 (2026-11-04)
- F5.15: referências de voz, várias por pessoa, para reconhecer a mesma voz em condições diferentes.

## 0.7.1 (2026-11-03)
- O pedido longo do Claude Haiku passa a ser cobrado por chamada, e não pela soma das tentativas.

## 0.7.0 (2026-11-03)
- F5.14: o Claude como provedor de LLM em todas as tarefas.

## 0.6.0 (2026-11-02)
- F5.13: barra de tarefas. Instância única, o ícone fixado abre o Histórico, e o Jump List leva a Gravar, Histórico,
  Fila e Configurações.

## 0.5.0 (2026-11-02)
A versão passou a acompanhar as entregas e a aparecer no Sobre e no nome do zip. Ela reúne o que entrou desde a 0.4.0:
- F2: processamento pós-reunião (diarização, perfis de voz, transcrição) e a revisão de falantes.
- F3: camada de LLM agnóstica (título, pré-resumo, ata com evidência, resumo executivo, transcrição revisada).
- F4: legenda ao vivo e resumo parcial.
- F5: Histórico, busca híbrida e chat com citações.
- F5.1: busca local sem custo, linha do tempo por falante e exportação em .docx.
- F5.2: ficha da pessoa, ata depois das vozes identificadas, dispositivos que chegam com o app aberto.
- F5.3: idioma por reunião, fila de processamento, avisos do próprio app, troca de dispositivo durante a gravação.
- F5.4: sistema visual nos temas claro e escuro, com ícones próprios.
- F5.5: vozes numeradas ("Voz 2") em toda saída.
- F5.6: ata, ações e resumo só a pedido; prompts editáveis; excluir reunião.
- F5.7: aviso de reunião em curso sem gravação.
- F5.8: executável do Windows (PyInstaller em pasta).
- F5.9: canais L e R que se recuperam sozinhos; o som segue o aparelho padrão do Windows.
- F5.10: "perguntar à base", um agente com SQL somente leitura e busca por sentido.
- F5.11: revisão de vozes, reunião aberta e linguagem da interface revistas.
- F5.12: o Sobre e o convite para apoiar o projeto.

## 0.4.0 (2026-10-24)
- F1 revisada: um arquivo de áudio por mês, reamostragem com estado, conexão SQLite por thread.

## 0.3.0 (2026-10-24)
- F1: captura em dois canais, SQLite, "Antes de gravar", widget flutuante, atalhos globais e assistente de primeiro
  uso.
