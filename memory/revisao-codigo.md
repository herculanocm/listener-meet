# Revisão de código: achados já decididos (não reapontar)

Quando ler: antes de revisar código ou propor correção. Um item daqui só volta com fato novo: o código mudou, ou
apareceu um caso real que a explicação não cobre. Achado novo confirmado entra aqui ao fechar a revisão. Critério:
corrigir só com caminho concreto de dano no uso real (perda de dado, queda, travamento, erro visível). "Provado" quer
dizer conferido por experimento. Tamanho-alvo: 9 KB.

## Não são defeito (o código já trata)
| Achado | Por quê |
| --- | --- |
| `--once` processa mais de um job (`worker.py`, `continue` no `None`) | o `None` só vem do pesado sem dependência; nada usa `--once` em produção |
| `processes.py` muda `argtypes` do `windll.kernel32` compartilhado | nenhuma função em comum com o resto do app; as bibliotecas têm `WinDLL` próprio |
| `Core.attach()` sem conferir `in_tx` | nenhum chamador em transação: a exclusão apaga o áudio numa conexão própria antes |
| `diar_overlap_s` e `whisper_overlap_s` não lidos das configurações | não são configuração (nem em `SPECS` nem em tela) |
| `JOB_DONE` gravado depois do `finish` com a reunião excluída | a cascata já levou o job; o `_event` engole o erro da FK |
| `done` de `Task` ou `StreamTask` ligado a lambda ou `partial` | roda na thread da interface (provado no PySide6 6.12) |
| `QTimer.singleShot(3000, self._finish_test)` sem contexto (`warmup.py`) | o método de QObject vira o contexto: fechado antes, nada dispara (provado) |
| Cancelar do assistente deixa o microfone aberto | o Cancelar encerra o app na hora |
| `stop()` da captura com `join()` sem prazo | a parada normal roda numa `Task`; só "Sair" e a emergência esperam, com teto de 10 s |
| Lambdas com `self` em `controller.py` (via `_run_task`) e `history.py` (menu) | nenhum prende widget sem dono (provado); o teste estático pega só `.connect(lambda …)` direto, de propósito |
| `register` dos atalhos com prazo de 2 s; `_errors` em duas threads | operações de dict são atômicas, e o `Event` ordena |
| Pausar, marcar ou mutar depois do `stop` do gravador | o controlador barra no estado SAVING; só o popup do marcador já aberto grava depois (inofensivo) |
| `IndexJobRunner` com a pausa dentro do laço | ele espera fora do laço (`rag/index.py`) |
| A limpeza fora de `finally` em três testes explicaria o instável do `test_call_watch` | os três rodam depois dele e só pulam a limpeza quando falham |

## De propósito (correções que alguém desfaria)
- O faulthandler grava em `<log>-crash.log`, sem rotação: no mesmo arquivo, ele segurava o log, e a rotação falhava
  no Windows (WinError 32; provado).
- A espera da pausa manual do job `llm` usa uma thread (`acheckpoint`), não `time.sleep` no laço: o vigia de 120 s
  derrubava o worker leve (provado).
- Depois de um logoff ou reinício cancelado, o app sai: antes ficava vivo sem banco, sem atalhos e sem aviso.
- `QMessageBox` de confirmação destrutiva sempre com o "Não" como botão padrão: o Enter apagava a gravação (provado).
- No chat do Claude, a recusa no streaming vira `RefusalError`, e o pedido nunca leva mensagem em branco nem começa
  por resposta: a API recusa (provado).
- O reenvio da resposta cortada cresce ao menos 8.192 tokens: antes quase não crescia nas tarefas pequenas (provado).
- O pedido longo do Claude Haiku é cobrado por chamada (`Usage.parts`), não pela soma das tentativas.
- Na instância única, o canal fecha no começo da saída, e o processo novo tenta a trava de novo por até 5 s: o
  `stop()` síncrono prendia o laço com o canal aberto (provado).
- Uma doação informada pela bandeja ou pelo Sobre não é desfeita pelo cartão à vista; o convite não aparece numa
  chamada que o aviso de reunião não vigia (provados).
- Na reunião aberta, Espaço e setas chegam ao player porque o foco não abre no título (provado).

## Reais e pequenos, aceitos por ora
Estão em "Dívidas técnicas", no `specs/backlog.md`. Não são novidade.

## Sandbox de "perguntar à base" (F5.10)
Corrigidos: a junção com `USING` ou `NATURAL` lia a lista de negação, porque o SQLite não chama o autorizador para a
coluna da junção (a chave de API e o e-mail vazavam; provado). Foi fechada em três camadas: as palavras recusadas,
`people` fora das visões e o `EXPLAIN`, que só deixa abrir as páginas-raiz das visões. Também: a memória sem teto
dentro do prazo, o Cancelar atrasado, o custo da resposta com o preço do modelo errado e a busca por palavra que
logava a expressão.

Tentados e fechados: CTE com o nome de uma visão sobre tabela negada; subconsulta; `sqlite_schema` e
`sqlite_temp_master`; `pragma_*`, também em maiúsculas; `load_extension`, `fts3_tokenizer` e `fts5`; `ATTACH` com
`mode=rwc`; `WITH … INSERT` em TEMP, `CREATE TEMP VIEW`, `DROP VIEW`, `PRAGMA query_only = 0` e `VACUUM INTO`; duas
instruções numa string; `dbstat` e `sqlite_dbpage` (não compilados); LIKE e GLOB patológicos; a resposta escapada (sem
link `listener://` injetável); a sandbox e o "Ver dados" abertos e fechados na mesma thread; a pergunta nova barrada
com outra em curso; `params` que não são texto; o cache refeito nos sete caminhos de escrita.

Aceitos: o `--downgrade` com o app aberto (o chat falha até reabrir; nada se perde); o FTS lido sem visão e sem filtro
e a CTE com nome de visão que ignora o filtro (o filtro é de sentido, não de sigilo); a contagem sem coluna de uma
tabela que uma visão lê ignora o filtro; `llm_calls` no `main` sob o autorizador; a resposta cancelada gravada sem
custo; a impressão digital que não vê estado, duração nem sala (validade de 10 min); `custos_llm` com filtro esconde
as chamadas sem reunião.

## Conferidos sem achado, por área
- **Revisão de vozes e token do Hugging Face (F5.11):** o token só pelo stdin; o filho morto no prazo, no Cancelar e
  na saída; CP3, CP9, CP11, CP15; privacidade do log.
- **Sobre e convite (F5.12):** CP9; CP15 (o e-mail só em `about.py`); a cópia para suporte sem caminhos; nenhuma rede.
- **Barra de tarefas (F5.13):** as vtables, os GUIDs e a PROPVARIANT do Jump List; o DACL do pipe; a trava (o handle,
  o acesso negado, o nome ocupado); os 256 bytes e o JSON inválido sem o conteúdo no log; os filhos e as sondas fora
  da trava. Aceito: no `.exe`, o log do processo novo não vai a lugar nenhum.
- **Claude (F5.14):** a forma do pedido por família (nenhum modelo 5.5 com ferramenta forçada nem `budget_tokens`); os
  10 esquemas depois do `provider_schema`; o `stream` com `betas` e `fallbacks`; a soma das partes do fallback; o
  `translate_error` com os erros dos três provedores; as sementes de preço idempotentes ao abrir; a chave e o conteúdo
  fora do log; nenhum parâmetro de amostragem enviado.
- **Busca ao escolher a pessoa (F5.25):** a escolha pelo id da linha; o Enter sem linha selecionada (também depois do
  clique no título ou do Ctrl+clique); o `deleteLater` no `finally` com o `exec` aninhado na saída; o filtro de tecla
  pelo `__dict__`; nada persiste; o log sem nome nem texto digitado. Aceitos, como na caixa de antes: o polling que
  recarrega a revisão com a janela aberta e o Enter segurado que confirma a voz seguinte.

- **Workspace F6.3 (revisão de 2026-12-01, D-132):** contadas com `ast` as funções e os tamanhos; o `select` +
  `MSG_PEEK` do SSE não consome bytes; o token na URL do `<audio>` não vai ao log (`log_message` vazio, só `path`); o
  `/api/debug/stats` só conta; as sondas Python exigem `--db`. Corrigidos na 0.22.1: prazo de 15 s nas chamadas longas,
  toast destruído perdendo o aviso, `_USER_CLUSTER`, seek vazando de reunião, `no-store` nas miniaturas, reset sem
  chaves, "Tentar de novo" velho. Aceitos (dívida no `backlog.md`): o LRU de áudio por janelas e não por bytes
  (48 kHz), o `screens_for_meeting` lendo BLOBs no snapshot, o processo do lançador do venv que sobra se o handshake
  estoura, a parada forçada sem rastro na casca, o toast destruído fechando o app quando é a última janela, os
  `.catch(() => {})` de ações sem retorno. A tela de conexão que remontava e o `liveEnabled` fixo saíram na 0.22.2.
- **Sondas e Workspace F6.4 (validação de 2026-12-01, D-135 a D-139):** a guarda de worker solto do `probe.mjs` só
  lista e só casa com a pasta da sonda (provado com um processo de teste); a parada do serviço de sonda só encerra o
  que ela lançou; a regra do prazo por método em `client.ts`; a chave do aviso de reunião é `detect.enabled`.
  Aceitos: o `useEffect` que guarda o último erro da conexão no shell; e, só com filhos de teste que caem na hora, o
  `EXIT` da tela antes do registro da sessão e o `starting` do ao vivo gravado depois do `crashed` (dívida no
  `backlog.md`).
- **Testes de interface e coleta de lixo (D-141):** o `collect_qt_garbage` do `tests/conftest.py` drena o
  `DeferredDelete` antes e depois do `gc.collect()` e vale também para testes só com `qapp`; `LISTENER_LLM=fake` no
  teste do ao vivo de `test_ata_a_pedido.py` não muda o que ele afirma (a parcial já usava o provedor falso).
- **Partida do serviço, F6.5 etapa 1 (D-142):** aceitos o `lambda` no lugar da função do sinal em `run_service`, o
  `log.exception` da recuperação (como o da parada em `lifecycle.py`), o comentário condensado da trava em
  `platform/base.py` e, no teste da ordem, a troca de `threading.Thread` e de `sys.stdout` pelo `monkeypatch`.
  `Win32Platform.instance_exists` resolve para a `Win32Taskbar`, não para o padrão da base.
- **Vigia do sidecar e parada, F6.5 etapa 2 (D-143):** aceitos o relógio falso trocado no módulo `time` inteiro de
  `lifecycle.py` nos testes da parada; "O serviço caiu 3 vezes nesta sessão." também quando o programa nem nasce;
  o filho que sai com 0 conta como queda. Corrigidos na etapa 3: o aviso de parada à vigia sem o mutex do acordar e
  o comentário de 12 s. A dívida do lançador do venv vale só no desenvolvimento (o pacote lança o core direto).
- **Workspace que religa e serviço que sai com a casca, F6.5 etapa 3 (D-146):** aceitos o aviso de relançamento
  chamado depois de a fase virar `Running` (a corrida só existe no teste e não apareceu em 20 repetições); a
  espera de até 5 s pelo `server_port` antes do `shutdown` quando o pai já morreu na partida; o `isdigit` de
  `LISTENER_PARENT_PID` (só a casca escreve a variável); a faixa medida no mesmo milissegundo nas duas abas da
  sonda (as duas são lidas na mesma volta do CDP).
- **Vida dos canais e thread dos aparelhos, F6.6 (D-150 a D-152):** corrigidos após calibração do revisor (`D-151`):
  `test_mic_and_echo` deixou de segurar a `device_queue` durante o `time.sleep` (`_MicTestLease` fecha handles
  abandonados em timeout in-flight já na thread dos aparelhos), `keep_awake(False)` passou a rodar na mesma thread via
  `DeviceQueue.post(..., wait_s=0.2)` (e limpa em falha de `Recorder.start()`), `server._send_stream` deixou de enviar
  HTTP 503 após `end_headers()`, `DeviceQueue` fechou as corridas de `start_background()` e `call()`/`stop()` e adotou
  PEP 695 (CP17). Aceitos: `_QueueTask.run` guardando `BaseException`; passo de 1 s esperando até 10 s na fila sem
  segurar a parada; canal lido da mensagem (`canal L`) quando a F5.9 não o grava nos dados; visibilidade da ilha e aviso
  pendente no `localStorage` (só canal e hora, por 10 s); `t.start()` sob `_lock` em `start_background()` (sem
  deadlock); `DeviceQueue.post()` reservado para encerramentos não-canceláveis (`keep_awake(False)` e fechamento
  pós-`attach`), logando só `type(exc).__name__` em `WARNING`; fallback `lease.close_once()` na thread chamadora sob
  trava única quando o fechamento na fila estoura prazo (`.stop()` dos streams Win32 não tem guarda de `main_thread`);
  `server.py` em 398 linhas (dividir ao mexer).
- **Workspace confiável, F6.7 (D-153, D-154):** corrigidos após 1ª revisão independente: `useVirtualRows.ts` trocou
  altura média global volátil por tabela por índice com `Float64Array` prefix-sum, busca binária `O(log n)` e âncora de
  `scrollTop` (eliminando saltos e tela em branco em falas de alturas variadas); `useDialogA11y` passou a guardar
  `onClose` em `useRef` (evitando roubo de foco em re-renders do pai); `useSettingsDraft.syncLearning` passou a
  atualizar `bundle.settings` junto com `bundle.learning` (sem ponto `U-221` preso) e removeu mutações de ref em
  updaters React; `useMeetingData.ts` passou a suprimir o eco SSE na janela de origem; `TranscriptPanel.tsx` moveu
  `extraActive` para wrapper `sr-only pointer-events-none` com `tabIndex={-1}`. Aceitos: `IslandActionError` inline na
  própria ilha (em vez de janela `toast` separada, com `"Tentar de novo"` e auto-resize); coalescência SSE leading-edge
  (`queueMicrotask` + cooldown 500 ms) com supressão bidirecional de eco (`400/450 ms`) em `useMeetingData.ts`; rascunho
  do Pré-voo somente em memória (`preflightDraft.ts`, nunca `localStorage`); amostra de 400 nós para `font_sizes` em
  `probe.mjs` (`LAYOUT_EXPR`); `meetings_api.py` (399 linhas), `PlayerDock.tsx` (396 linhas) e `probe.mjs` (395
  linhas) próximos do teto (dividir ao mexer).

- **Limpeza final do PySide6, F6 Lote W3 (D-155):** revisão independente (`pronto para validação`, 0 bloqueios);
  corrigidos `if sys.platform != "win32": return 0` em `scripts/perf/common.py:performance_mask()`, comentário obsoleto
  de `pytest-qt` em `tests/test_log.py` e referência histórica em `scripts/probe_f66_metrics.py`. Aceitos:
  `recover_startup(rt, db_dir=None)` mantendo o parâmetro com `del db_dir` para não editar `server.py` (398 L);
  `OpenTarget`, `platform/common/process.open_command` e `win32/jumplist.py` preservados sem chamador após remoção de
  `--open` em `__main__.py`; `listener/__main__.py` retornando código `2` via `print(..., file=sys.stderr)` seguro
  também com `stdout=stderr=None` em `--windowed`.
- **Remoção do ao vivo, parcial e sugestões (0.27.0, D-157):** revisão independente (`pronto para validação`, 0
  bloqueios); corrigidos (`48b2859`): arquivo de log dedicado `*-prepare.log` (respeitando `log.path`) e fallback
  `bootstrap.read_db_dir` em `listener/llm/local_prepare.py`, 97 `.pyc` órfãos limpos, comentários residuais em
  `meetings_api.py`/`recorder.py` e espera determinística em `tests/test_service_screen.py`. Aceitos: esquema SQLite
  permanece v12 (`captions`, `suggestions`, `suggestion_options`, `suggestion_screens` e `presets.live_*` preservados
  por `CP3`, com cascata/desvínculo mantidos); `MinutesCtx.screens` mantido vazio em `prompts/minutes.py` para preservar
  `minutes/2.2` e snapshots; `summaries_map` aceita `kind='partial'` legado; badge `"Ao vivo · MM:SS"` em
  `ActiveRecordingView.tsx` é estado visual da gravação.
- **Reprodução da tela gravada, F6.8 (0.28.0, D-158):** revisão independente (`revisor-etapa`, 2ª rodada: `pronto para
  validação`, 0 bloqueios); corrigidos após a 1ª rodada (`01ea1cb`): separação `appliedKey`/`loadingKey` com
  `cancelPendingLoad` em `useScreenPlayback.ts` (incluindo corrida `A->B->A` em `C1-r2`), renovação em `resync` testada
  em `screen_playback.flow.mjs`, remoção de `pendingSeekSec`, redução de complexidade (`<= 10`) e CRLF/`## Código` da
  spec. Aceitos: `list_meetings` preservando `has_screen` pela coluna `meetings.screen_file` (orçamento `<= 20` SQL da
  F6.3) enquanto `get_meeting_detail` verifica `store.screen.list_chunks(meeting_id)`; leitura de um pedaço MP4 por vez
  em `stream_meeting_screen_chunk`; `router.py` em 400 L exatas (dividir ao mexer); `verifyResyncRenewal` validando
  `v.load()` + recarga de `/screen/chunks` + `playbackRate` sem exigir novo GET de `/chunks/1` quando o token não muda
  no mock (MultiBuffer em RAM do Blink).
- **Re-identificação retroativa e saúde de vozes, F6.12 (0.29.0, D-159):** revisão independente (`revisor-etapa`, 2ª
  rodada: `pronto para validação`, 0 bloqueios); corrigidos após a 1ª rodada (`0d74757`): inicialização de
  `RetroactiveVoiceModal` aguardando `!loading && !error` + interseção de `validSelected` (`B1`/`C6-r2`), cosseno médio
  *leave-one-out* + regra relativa `>= 3` em `voice_health.py` (`B2`), guarda SQL atômica em `voice_reid.py` (`B3`),
  liberação de atas adiadas via `review_people_api._release_deferred` (`B4`), `--warning`, `_batch_clip_ranges` sem
  `words_json` e extração de `RetroModalFooter` (`<= 50` L). Aceitos: `list_unknown_clusters` usando job vigente
  `COALESCE(MAX(DONE), MAX(ACTIVE))` alinhado a `current_job_id`; `router.py` dividido com `router_sub.py` (333 L / 109
  L); `bench 1j` contabilizando `/api/people` + `/api/people/voice-health` preservando `GET /api/people <= 5` SQL e
  carga preguiçosa de `/api/people/unknown`.

- **Modelos de ata por tipo de reunião, F6.10 (0.30.0, D-160):** revisão independente (`revisor-etapa`, 2ª rodada:
  `pronto para validação`, 0 bloqueios); corrigidos após a 1ª rodada (`ad276ef`): mascaramento de `minutes_template.*`
  no log `DEBUG` via `prompt_settings.shown` em `listener/store/settings.py:_shown` (`B1`), restauração do padrão ao
  salvar texto vazio em `save_template_guidance` + sincronização imediata do rascunho em `MinutesTemplatesCard.tsx`
  (`B2`), remoção do campo fora de escopo `include_screen` (`B3`), leitura tolerante `template_from_data_json` contra
  `data_json="null"` (`C1`), cobertura completa de modo hierárquico/regeneração/HTTP 400 (`C2`), acessibilidade
  `aria-pressed`/`aria-label`/`maxLength` (`C3`), `main_version = self._version(conn, "main")` (`C5`) e extração de
  `TemplateEditorBody` (`<= 50` L). Aceitos: `BUILTIN_MINUTES_TEMPLATES` estático em `MinutesTemplateSelect.tsx` (zero
  fetch extra em Pré-voo e Reunião); `meetings_api.py` em `398` L (dividir na próxima feature).

- **Séries e Projetos, F6.11 (0.31.0, D-161):** revisão independente (`revisor-etapa`, 2ª rodada: `pronto para
  validação`, 0 bloqueios); corrigidos após a 1ª rodada (`33ee114`): retorno local sem chamada paga à LLM em
  `glossary_task.py:request_glossary` quando apenas `series_id` é informado (`B1` + ajuste R2) e rótulo de origem em
  `usePreflightBriefing.ts`; replay de `"Ver dados"` respeitando `trace.filtros` (`C1`); extração de
  `AskThreadsSidebar.tsx` e `AskSqlTrace.tsx` baixando `AskBasePage.tsx` para 314 L (`<= 360` L, `C2`); suporte a
  `series` + SSE em `StandaloneMeeting.tsx` e `useMeetingData.ts` (`C3`); derivação de `effectiveSeriesId` sem
  `useEffect` contra série excluída (`C4`); normalização estrita de `minutes_template` e rejeição de `bool` em
  `_ask_filters` (`C5`). Aceitos: `MeetingsRepo.overview` com `LEFT JOIN series` mantendo `GET /api/meetings` em 9 SQL
  (`<= 20` SQL); `meetings_api.py` dividido com `meetings_list.py` (255 L / 170 L); `meetings.py` no teto exato de 400 L
  (dividir ao mexer); TEMP `_series(serie_id, nome, descricao)` alinhada à visão `series`; `semantic.fingerprint` usando
  `blake2b(digest_size=8)` sem PII.
- **Capítulos visuais da tela e contexto visual na ata, F6.9 (0.32.0, D-162):** revisão independente (`revisor-etapa`,
  3 rodadas: `pronto para validação`, 0 bloqueios); corrigidos após a 1ª e 2ª rodadas (`ac92709`): `full_meeting` em
  `tests/test_store_delete.py` populando `screen_chapters` (`B1`), guarda `SELECT 1 FROM meetings` em
  `replace_for_meeting` + `meeting_lock` em `delete_meeting` + verificação de `screen.list_chunks` contra corrida
  inter-processo (`B2`), limpeza de `entries` ao trocar `meetingId` + `timeoutMs: 120_000` + recuperação de erro em
  `ScreenChaptersStrip.tsx` (`B3`), preservação de `include_screen` em `llm_requests._trim` e comparação efetiva em
  `_enqueue_or_join` (`B4`), `await asyncio.to_thread(_select_minutes_visual_thread)` com `store.close_thread()` no
  `finally` contra o `loop-watchdog` de 120 s (`D-058`), `jobconfig.image_capable` em 1 SQL, acessibilidade `<nav>` +
  `aria-describedby` e divisão de `MeetingDocPanel.tsx`, `ScreenChaptersStrip.tsx` e `useMeetingActions.ts` (`<= 50` L).
  Aceitos: `_MEETING_LOCKS` em `listener/media/screen_chapters.py` sem eviction (custo desprezível);
  `ScreenChaptersStrip.tsx` preservando capítulos carregados em falha silenciosa de recarga (`error && entries.length
  === 0`); `prompts/minutes.py` preservando `minutes/2.2` byte a byte sem imagens; `estimate_visual_count` usando
  `min(max_images, len(chunks))` antes da primeira extração; `SettingsPage` derivando `llm.minutes_*` de `SPECS`.
- **Recorte de trecho e print da tela para compartilhar, F6.13 (0.33.0, D-163):** revisão independente (`revisor-etapa`,
  2 rodadas: `pronto para validação`, 0 bloqueios / 0 `corrigir`); corrigidos após a 1ª rodada (`961e0f1`):
  `AbortController` + cancelamento em desmontagem/troca de `meetingId` em `ShareClipModal.tsx` (`useShareClipActions` +
  `aliveRef`/`genRef` em `useClipAudioPreview`, `B1`) e `MeetingScreenPanel.tsx` (`useCopyScreenFrame`, `B2`), inputs
  string controlados `startText`/`endText` sem vazar `NaN` (`B3`), bloqueio de cópia durante `loading` + `canExportMp4`
  no intervalo carregado + limpeza de `actionError` (`B4`), extração de `useTranscriptHoverBar` (`<= 50` L, `C1`),
  preservação do carimbo `-<t0>-<t1>` e `.strip()` em `clip_filename` (`C2`), `formatActionError` + `onRetry` (`C3`),
  validação estrita de inteiros (`float("inf")` -> `TypeError`) e `fmt=""` (`ValueError`, `C5`) e testes/sonda de
  `hover`, `Tab`/`Shift+Tab`, cancelamento em voo e MP4 com pausa (`C4`). Aceitos: `_wav_clip_bytes` usando
  `blocks(clipped, Chunks)` + `gain_for` em vez de `mix_meeting_audio` (pula pausas como MP3/MP4); `server.py` em 399 L
  (dividir ao mexer); rotas de leitura `extract_screen_frame`/`format_clip_quote`/`export_clip_bytes` sem `meeting_lock`
  (sem escrita no SQLite; exclusão concorrente devolve 404 ou mídia sem corromper).
- **Nomes curtos consistentes, apelidos e agrupamento na transcrição, F6.14 (0.34.0, D-167):** revisão independente do
  agente arquiteto (2 rodadas: `APROVADO`, 0 bloqueios / 0 `corrigir`); corrigidos após a 1ª rodada: `quals` atômicos
  (`meta_value -> list[str]` + `extend`/`push`), `_unit_in_label` ignorando partículas e espelhamento 1:1 do laço único
  `expandUnits -> disambiguateByMeta -> unlockNickSurnames` + `roleInDisplayName` entre `voices.py` e `speakerNames.ts`
  (`B1`), `min-w-0 w-full` nos inputs de grid em `PeopleForms.tsx` e `ReviewSubPanels.tsx` (`B2`), `<span className="sr-only">`
  substituindo `aria-label` nas falas continuadas (`C1`), remoção de nome pessoal em 3 testes novos (`C2`, `CP15`) e
  fallback `owner_text` para ação órfã em `_serialize_meeting_actions` (`C3`). Aceitos: `store/migrations.py` lendo
  constantes/mapas via namespace de `store/core.py` em tempo de execução para preservar monkeypatches de testes sem
  import circular; `TranscriptPanel.tsx` derivando `effectiveSpeakerFilter` no render + `useEffect` limpando filtro
  obsoleto para evitar flash de lista vazia e reativação tardia caso `"u:Voz N"` reapareça; paridade 1:1 mantida em
  `voices.py` e `speakerNames.ts` com `quals` atômicos.
- **Exclusão rápida e ações em massa em Reuniões, F6.15 (0.35.0, D-168):** revisão independente (`research`,
  2 rodadas: `pronto para validação`, 0 bloqueios / 0 `corrigir`); corrigido na 1ª rodada (`59ba4f7`): extração de
  `ui/src/lib/meetingEvents.ts` (`classifyMeetingsChanged` + `isSeriesEventRelevant`) e `"series.changed"` em
  `SSE_EVENT_NAMES`, eliminando `GET` em outras janelas em `useScreenPlayback.ts`, `MeetingExportMenu.tsx` e
  `PlayerDock.tsx` (B1/C3), além de `_seed_perf_meeting` (C1), asserção real de `space.pending` (C2) e teste via Node
  em `test_service_meetings_bulk.py` (C4). Aceitos: `meeting_lock` centralizado em `listener/store/screen_chapters.py`
  (mantém exclusão livre de `PIL`); ordem `meeting_lock -> rt._lock`; `_SpaceReclaimWorker` com `permanent=True` em
  `shutdown()`; `deleteTriggerRef` + `modalOpenFlag` em `MeetingsPage.tsx`.

## Vistos e deixados de fora
Sem efeito no uso, ou decisão de UX: código morto e duplicado; arquivos acima de 400 linhas (dividir ao mexer); SQL
curto na thread da interface; as listas de apps de reunião em `platform.py` e `activity.py`; riscos sem chamador
(`transaction` dentro de `snapshot`, `Core.close` com conexões de outras threads); acessibilidade (medidor e linha do
tempo sem leitor de tela). Reapontar só com medida ou caso real.
