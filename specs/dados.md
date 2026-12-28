# Modelo de dados (CP9)

Quando ler: ao tocar em qualquer tabela. Este arquivo é o dono único das tabelas: as specs citam a tabela e dizem só o
que muda. A verdade executável está em `listener/store/schema.py` e `core.py`. Tamanho-alvo: 20 KB.

## Arquivos
- `listener.db` (schema `main`): tudo, menos o áudio. As chaves estrangeiras valem só aqui.
- `listener-audio-AAAA-MM.db` (schema `audio_AAAA_MM`): um arquivo por mês de `meetings.started_at`, com
  `audio_chunks` e `schema_migrations` próprios. O do mês corrente é anexado na abertura; os outros, sob demanda, até 8
  por conexão (D-003, D-039). O `listener-audio.db` antigo segue lido como schema `audio`.
- `listener-screen-AAAA-MM.db` (schema da tela do mês; F5.27, D-113): um arquivo por mês de `meetings.started_at`, com
  `screen_chunks` e `schema_migrations` próprios, criado e migrado pelo app ao começar a gravar a tela. Anexado sob
  demanda na mesma fila do áudio: os 8 anexos por conexão contam os dois; o anexo novo é recusado dentro de transação ou
  snapshot. Nasce com `auto_vacuum` incremental, para "Apagar a tela desta reunião" devolver o disco pelo espaço a
  liberar.
- WAL em todos; `page_size` de 32 KB nos de áudio e nos da tela. Datas em ISO 8601 local, com offset.
- Fora do SQLite, por decisão: o ponteiro `db-location.json`, na pasta de configuração do sistema (D-029), e o arquivo
  de log (D-033).

## Tabelas
A coluna "Esquema" diz a versão do `main` em que a tabela mudou pela última vez. Quase toda tabela tem também
`created_at` ou `updated_at`; `schema_migrations` guarda as migrações aplicadas em cada arquivo. Tabelas e colunas
conferidas contra um banco novo na v16.
| Tabela | Arquivo | Colunas principais | Feature | Esquema |
| --- | --- | --- | --- | --- |
| settings | main | key PK, value, scope (`now` ou `next_recording`), updated_at | F1 | v1 |
| presets | main | id, name UNIQUE, mic_device_id, mic_device_name, source_kind (`app` ou `system`), source_exe, sample_rate, is_in_room; colunas legadas v7 `live_enabled` e `live_names` preservadas no esquema sem novas escritas (CP3, D-157) | F1 | v7 |
| people | main | id, name, nickname (v16, F6.14: "Como chamar / Apelido" opcional), email, role, company, notes, is_me | F1, F6.14 | v16 |
| providers | main | id PK texto, kind, api_key, model (F3: modelo de embeddings), params (JSON), is_active_llm, is_active_embed, fast_model, strong_model, models_json (cache de `list_models()`), tested_at, latency_ms, base_url (nulo, P9); linhas `gemini`, `openai`, `anthropic` (Gemini ativo por padrão, CP14), `huggingface` (token, CP10) e `local` (F5.1, só embeddings na CPU, sem chave, criada sob demanda por `ensure_local`) | F1, F2, F3, F5.1 | v6 |
| meetings | main | id, title, title_llm (F3: sugestão da LLM, com `revisions`), started_at, ended_at, duration_ms, platform, preset_id, status, expected_participants, is_in_room, notes, audio_file (v3), language (v4, D-013), glossary e expected_people_json (v6: warm-up), goal (v10, F6.1: "Meu objetivo nesta reunião", definido no pré-voo ou durante a gravação; nunca no "Perguntar à base"), screen_file (v12, F5.27: o arquivo da tela; nulo = nunca gravou a tela; fica depois de "Apagar a tela", e "tem tela" quer dizer "tem pedaços"), minutes_template (v13, F6.10: modelo de ata escolhido; nulo equivale a `"padrao"`), series_id (v14, F6.11: FK para `series(id)` com `ON DELETE SET NULL`). Status: gravando, pausada, gravada, cancelada, interrompida, processada, revisada | F1, F2, F3, F5.27, F6.1, F6.10, F6.11 | v14 |
| series | main | id, name UNIQUE, description, glossary, default_participants, minutes_template, created_at, updated_at; agrupa reuniões recorrentes (excluir apenas desvincula `meetings.series_id`, CP3) | F6.11 | v14 |
| screen_chapters | main | id, meeting_id (FK cascade), idx, t_ms, chunk_idx, width, height, diff_score, jpeg BLOB (miniatura `<= 480 px`), created_at; `UNIQUE(meeting_id, idx)`; dado derivado limpo em `DELETE /screen` e em cascata ao excluir reunião (`CP9`) | F6.9 | v15 |
| screen_chunks | tela do mês (`listener-screen-AAAA-MM.db`) | id, meeting_id, idx, t_start_ms, t_end_ms (o pedaço cobre exatamente [t_start_ms, t_end_ms) no tempo da sessão; entre dois pedaços não houve tela), frames, width e height (o quadro fixo do pedaço), codec (o nome do FFmpeg, `libx264`), mp4 BLOB (um MP4 fragmentado autocontido que começa num quadro-chave, pts em ms relativos a t_start_ms); UNIQUE(meeting_id, idx); sem FK entre arquivos: órfãos só são reportados (CP3) | F5.27 | v12 |
| audio_chunks | audio_AAAA_MM (um por mês; `audio` = legado) | id, meeting_id, channel (L ou R), idx, t_start_ms, frames, sample_rate, gap_frames, flac BLOB; UNIQUE(meeting_id, channel, idx); sem FK entre arquivos: órfãos só são reportados (CP3) | F1 | v1 |
| markers | main | id, meeting_id (FK cascade), t_ms, note | F1 | v1 |
| events | main | id, meeting_id (FK cascade; nulo = evento do app), t_ms, type, data JSON. Tipos: start, pause, resume, mute, unmute, marker (F4: `origin` legenda ou parcial), source_change, device_lost, device_back, device_change (F5.3: id do endpoint, acompanha, motivo; nunca o nome), echo_warning (F5.9: eco após troca de microfone, correlação e atraso), alert, warning, stop, cancel, error; F2: job_start, job_step, job_done, job_error, job_cancel, profile_confirm; F4: live_started, live_degraded, live_stopped (gravados pelo processo ao vivo, com os contadores) e live_cpu (pelo app, `app_pct` e `live_pct`); F5.2/F5.6: llm_deferred, llm_released, llm_requested, llm_chained (fila adiada/encadeada de ata e resumo); F5.11: o `stop` leva `signal_ms` por canal (o tempo com sinal; reunião antiga não tem o campo); F5.16: o `job_done` sem diarização leva `sem_diarizacao` (`{"motivo": "token"}`) nas `timings`; F5.27 (pelo app, no tempo da sessão; o monitor sempre pelo número, nunca pela chave do sistema): screen_start (o monitor, o tamanho, `fps` e `max_side`; também quando o mesmo monitor volta e no relançamento depois de uma queda), screen_switch (o monitor novo e o tamanho), screen_lost (o monitor), screen_stop (o resumo do gravador daquela sessão: quadros, pulados, falhas, tempos p50 e p95; os pedaços gravados e não gravados; `reason`: `usuario`, `reuniao`, `perdido` = a reunião parou com o monitor fora, ou `queda`), screen_deleted (U-184: `chunks` e `bytes`, `t_ms` nulo) | F1, F2, F4, F5.2, F5.3, F5.6, F5.9, F5.11, F5.16, F5.27 | v1 |
| revisions | main | id, entity, entity_id, field, before, after, author (só acréscimo). Na F6.27, o campo `minutes_check` de `summary` registra em `after` o aceite manual por tipo de alerta, item, versão e identificador das fontes. | F1, F6.27, F6.28 | v1 |
| segments | main | id, meeting_id, channel, t_start_ms, t_end_ms, text, text_llm, cluster (rótulo local), person_id, role_at_time (D-016), confidence, attribution (pyannote, usuario, llm, canal), source (`final`), words_json, cluster_id, job_id (v4) | F2 | v4 |
| captions | main | legado v7 (preservada por CP3 sem novas escritas, D-157; cascata em `delete_meeting` e anonimização em `forget_person`/`merge_people`): id, meeting_id (FK cascade), channel, t_start_ms, t_end_ms, text, person_id, label, confidence, model, latency_ms, created_at | legado | v7 |
| summaries | main | id, meeting_id, kind (`pre_summary`, `minutes`, `executive`; linhas antigas `partial` seguem legíveis por CP3), t_until_ms, text_llm (Markdown do projeto), text_edited, provider, model, data_json (saída validada), prompt_version, job_id (do job pai), call_id, status (atual, superada, erro), language. "Gerar de novo" insere `atual` e marca a anterior `superada` | F3 | v6 |
| action_items | main | id, meeting_id, summary_id, text, owner_person_id (só quando casa com `people`), owner_text, due (AAAA-MM-DD), t_ms e segment_id (evidência; nulo = "sem evidência"), job_id, status (aberta, feita, descartada, superada), created_at | F3 | v6 |
| voice_profiles | main | id, person_id, model, dim, centroid BLOB float32, n_samples, threshold (nulo = global), sim_mean, sim_std, calib_n; único (person_id, model). F5.15: espelho do último cálculo, refeito a cada confirmação e desfazer (a média única das amostras ativas e a calibração das notas de cada amostra contra o resto do grupo); o casamento usa as referências e o limiar calculados na carga, nunca a coluna (A-03) | F2, F5.15 | v4 |
| voice_embeddings | main | id, profile_id, meeting_id, segment_id (nulo após reprocessar), cluster_id, vector BLOB, source (cadastro, confirmacao, automatico; invalidado = confirmação corrigida, fora do perfil e do limiar, nunca apagado), platform (Q9); F5.15: as ativas (cadastro e confirmacao) se agrupam nas referências da pessoa | F2 | v4 |
| rag_chunks | main | id (AUTOINCREMENT), meeting_id (FK cascade), kind (`ChunkKind`: transcricao, decisao, acao, destaque, pendencia, proximo_passo, ata, executivo, reuniao), t_start_ms (nulo = sem tempo), t_end_ms, seg_first e seg_last (só dica: a navegação usa o tempo), title, speakers, person_ids (JSON), text (corpo), text_hash (tipo, data, falantes e texto; o título só fora da transcrição, F5.18 PF-29: `rag/chunk_hash.py`, com o hash legado migrado no lugar pela primeira varredura), job_id (pipeline vigente), created_at; mais `rag_fts` (FTS5 de conteúdo externo, `unicode61 remove_diacritics 2`, `rank` bm25(3, 2, 1), gatilhos de inserção, remoção e `UPDATE OF title, speakers, text`; o FTS5 é requisito da v8). Dado derivado, refeito pelo diff do job `index` | F5 | v8 |
| rag_vectors | main | id (AUTOINCREMENT), chunk_id (FK cascade), model (`gemini/gemini-embedding-001@768`), dim, vector (float32 normalizado), sig (sinal de v − μ empacotado), created_at; único (chunk_id, model). Busca em numpy, sem sqlite-vec (D-048) | F5 | v8 |
| rag_models | main | model PK, dim, mu (média dos vetores; refeita a cada dobra até 2 mil, então congelada), mu_n, backfill (1 = a varredura completa os vetores deste modelo: o primeiro do índice ou o confirmado por "reindexar"), updated_at | F5 | v8 |
| processing_jobs | main | id, meeting_id (FK cascade), kind (meeting, reprocess, embed_range; F3: llm, classe leve; F5: index, classe leve, depois dos llm e com a varredura por último), status (pendente, rodando, pausado, concluído, erro, cancelado), step (F3: identify, minutes, executive, pre_summary, title, revise, test; F5: index_text, index_vectors), progress, error, attempts, params_json (llm: tasks, parent_job_id, auto; F5 index: reason pipeline, llm, review, edit, sweep ou reindex, force e not_before, a espera durável das edições), config_json (snapshot `pipeline.*`; llm: `LlmJobConfig` sem chave), cancel_requested, heartbeat_at, worker_pid, claimed_at, started_at, finished_at, timings_json (llm: cost_usd, skipped, done; index: trechos, vetores e a nota dos faltantes; F5.16: `sem_diarizacao` com o motivo quando o job transcreveu sem o token do Hugging Face, lido pela reunião aberta e pela fila) | F2, F3, F5, F5.16 | v8 |
| clusters | main | id, meeting_id (FK cascade), job_id, channel, cluster (SPK_n; L = usuário), speech_ms, centroid BLOB, model, person_id (sugestão ou confirmação), similarity, margin, status (auto, confirmado, ambíguo, sem_nome, ignorado), merged_into; F3: llm_person_id, llm_name, llm_confidence, llm_evidence_json (só em ambíguo e sem_nome, via `set_llm_suggestion`, CP11), decision_source (auto, usuario, usuario_pyannote, usuario_llm, usuario_outro) | F2, F3 | v6 |
| job_artifacts | main | job_id (FK cascade), step, idx, data BLOB (JSON zlib mais float32), PK (job_id, step, idx); dado derivado, apagado ao concluir; F3: `ok` por tarefa concluída e notas por bloco da ata hierárquica | F2, F3 | v4 |
| llm_calls | main | id, meeting_id (nulo = glossário antes da reunião ou reunião apagada: Cancelar mantém a chamada paga, para o custo do mês, sem a reunião e sem o pedido e a resposta guardados), job_id (do pai), task (F4: partial; F5: rag_embed, por lote do índice com a reunião ou da consulta com reunião nula e strategy `query`, e rag_chat, do chat global, com reunião nula; F5.10: rag_sql, cada rodada de "Perguntar à base", e rag_answer, a resposta em streaming, as duas com reunião nula; F5.20: suggest, cada sugestão ao vivo, com a reunião, e suggest_memo, o memorando, com reunião nula), provider, model, prompt_version, schema_hash, input_tokens, output_tokens, cached_tokens, audio_tokens, cost_usd (nulo = sem preço), latency_ms, status (ok, erro), error (redigido), strategy (direct, map_reduce:n, stream, canary; F5.20: stream_estimated, a sugestão cancelada no meio ou que estourou o prazo de 30 s, com o custo estimado pelos caracteres e, na F5.21, 2.400 tokens por imagem), request_blob e response_blob (zlib, se `llm.store_payloads`; F5.21: a imagem entra no pedido só como o rótulo em `images`, nunca os bytes), created_at | F3 | v6 |
| chat_messages | main | id, meeting_id (FK cascade; nulo = chat global ou órfã da reconstrução da v8), thread_id (F5, FK cascade), role (user, assistant), text, provider, model, citations_json (F3: [{t_ms, segment_id}]; global: [{alias, meeting_id, t_ms, cited_ms, segment_id}]), cost_usd, rating (U-027: 1, 0 ou nulo), trace_json (F5.10: os passos de "Perguntar à base", `rag/trace.py`: cada rodada com a nota, o custo e o tempo; cada consulta com o SQL, os `params`, o objetivo, as linhas, os ms e a categoria do erro; cada busca com o texto, quantos trechos e os ms; por que parou e os filtros da pergunta, incluindo exclusões. A F6.26 acrescenta `cobertura` opcional com contagens históricas, modo, modelo de vetores e indicação de lacunas. Sem linhas de resultado), created_at | F3, F5, F5.10, F6.26 | v9 |
| chat_threads | main | id, title (primeira pergunta), created_at: conversas do chat global | F5 | v8 |
| suggestions | main | legado v10/v11 (preservada por CP3 sem novas escritas, D-157; cascata mantida em `delete_meeting`): id, meeting_id (FK cascade), ... | legado | v11 |
| suggestion_options | main | legado v10/v11 (preservada por CP3 sem novas escritas, D-157; cascata mantida via `suggestions`): id, suggestion_id (FK cascade), ... | legado | v11 |
| suggestion_screens | main | legado v11 (preservada por CP3 sem novas escritas, D-157; cascata mantida via `suggestions`): suggestion_id (PK e FK cascade), ... | legado | v11 |
| llm_prices | main | provider, model (id ou prefixo de família), input_usd_m, output_usd_m, cached_usd_m, audio_usd_m, updated_at; PK (provider, model); sementes do projeto, editáveis na sub-aba | F3 | v6 |

## Índices
| Esquema | Índices |
| --- | --- |
| v1 | `markers(meeting_id, t_ms)`; `events(meeting_id, t_ms)`; `idx_chunks_meeting(meeting_id, channel, t_start_ms)` em cada arquivo de áudio |
| v4 | `segments(meeting_id, t_start_ms)`; `clusters(meeting_id)`; `processing_jobs(status, id)`; `voice_embeddings(profile_id)`; único `voice_profiles(person_id, model)` |
| v6 | `summaries(meeting_id, kind)`; `summaries(job_id)`; `action_items(meeting_id)`; `llm_calls(meeting_id, id)`; `chat_messages(meeting_id, id)` |
| v7 | `captions(meeting_id, t_start_ms)` |
| v8 | `processing_jobs(meeting_id, kind, status)`; `rag_chunks(meeting_id, t_start_ms)`; `rag_vectors(model, id)`; `chat_messages(thread_id, id)` |
| v10 | `suggestions(meeting_id, id)`; `suggestion_options(rated_at)` |
| v14 | `idx_meetings_series` em `meetings(series_id)` |
| v15 | `idx_screen_chapters_meeting` em `screen_chapters(meeting_id, t_ms)` |

## Regras
- Nada apaga dados sem o usuário pedir (CP3). As únicas remoções são: Cancelar da gravação em curso; Reprocessar
  (troca atômica dos clusters e segments do job anterior no último passo, com as decisões humanas transportadas por
  cosseno); excluir reunião (tudo dela em cascata, áudio, tela e legendas inclusive; os perfis de voz ficam; D-063);
  apagar pessoa (o perfil e os vetores de voz dela); e "Apagar a tela desta reunião" (só os pedaços da tela, F5.27).
- `revisions` registra toda edição humana. Na F6.21 (D-177), o campo `minutes_items` da entidade `summary`
  registra decisões, pendências e ações confirmadas com suas referências de origem. `minutes_source` nos
  resumos registra a versão da ata usada. A versão combina o ID da ata, a última revisão do texto ou dos
  itens e a última revisão de texto, responsável ou prazo das ações. A edição livre posterior à confirmação
  suspende o uso dos itens no briefing até nova revisão. A F6.22 verifica o conjunto em leitura (D-178).
  Ambas usam o esquema v16.
- F6.24 (D-180). Na v16, as revisões `series_change` e `series_review` da entidade `summary` referenciam
  a ata de destino. A primeira guarda referências às versões, itens e segmentos das duas reuniões e a
  segunda registra a resposta e a proposta avaliada. A validade depende das duas origens e da série.
  Esses campos não alteram a versão da ata da F6.21.
- F6.25 (D-181). A revisão `awaiting` de `action_item` registra em `after` o ID do responsável cuja entrega
  o usuário aguarda ou nulo quando desmarca. Só vale para o perfil vinculado à ação e perde efeito com
  uma revisão do responsável. Não altera a versão da ata. O radar usa o esquema v16.
- F6.28 (D-184). `summary.proposal_accepted` registra em `after` o ID da ação aceita na ata que sugeriu
  a baixa. O aceite e a mudança de estado são atômicos. A recusa usa `resolved_actions[].ignored` da F6.1.
  Nenhum dos dois altera a versão da ata na F6.21. Sem migração.
- `*.db` nunca no git nem em pasta sincronizada.
- As chaves de API ficam em `providers.api_key`, nunca em `config_json`, em log ou em mensagem de erro (CP10).
- F6.32. A OpenAI usa `{items, fetched_at, scope}` em `providers.models_json`. A data é o instante Unix
  em segundos da consulta válida. O escopo é um identificador aleatório renovado ao trocar ou limpar a chave.
  Sem data, a lista é considerada vencida. Os outros provedores mantêm o formato de lista.
- `events.data` passa pelo `json_default` (numpy e datas; o resto é erro).
- Cada migração roda inteira num `BEGIN IMMEDIATE`; `user_version` acompanha.

## Chaves de `settings`
Os padrões e a lista completa estão em `listener/config/defaults.py`; o tipo, a faixa e o escopo, na tabela `SPECS`.
| Grupo | Chaves |
| --- | --- |
| `app.language` | idioma padrão do app (pt-BR ou en), usado na transcrição e na LLM |
| `capture.*` | `mic_rate`, `target_rate`, `chunk_seconds`, `silence_rms`, `l_alert_seconds`, `r_alert_seconds`, `echo_corr_min` |
| `hotkeys.*` | atalhos globais (`start`, `pause`, `stop`, `mark`, `mute`, `history`) |
| `log.*` | `path` e `level` |
| `detect.*` | F5.7: aviso de reunião sem gravação: `enabled`, `seconds`, `remind`, `apps`, `off`, `other_apps` |
| `warmup.last_*` | última escolha do "Antes de gravar" |
| `pipeline.*` | `auto_start`, `pause_on_record`, `transcriber`, `whisper_model`, `whisper_hq`, `whisper_window_s`, `diar_window_s`, `torch_threads`, `models_dir`, `glossary`, `threshold`, `margin`, `ref_cos` e `max_refs` (referências de voz), `embedding_batch` (lote dos embeddings da diarização, em trechos), `echo_gate` (eco do L zerado fora da sala presencial); internas: `paused_until`, `paused_manual`, `rtf_json` |
| `llm.*` | `ask_last`, `auto_tasks`, `cost_alert_usd`, `max_parallel`, `audio_second_opinion`, `minutes_visual` (F6.9), `minutes_max_images` (F6.9, `0..16`), `glossary_enabled`, `store_payloads`, `proxy_url`, `ca_bundle`, `system_certs` |
| `minutes.*` | F6.2: `learn` (aprendizado de estilo da ata); internas: `memo`, `memo_at`, `memo_edits` |
| `minutes_template.<id>` | F6.10: instrução customizada (até 1.500 caracteres) por modelo de ata (`padrao`, `one_on_one`, `tecnica`, `cliente`, `entrevista`); mascarada no log via `prompt_settings.shown` |
| `screen_rec.*` | F5.27: `fps` (1, de 1 a 5) e `max_side` (1920, de 960 a 3840), que valem no próximo pedaço, mesmo gravando; interna: `monitor` (a chave do último monitor escolhido, gravada pelo controller ao começar) |
| `rag.*` | `auto_index` (vetores automáticos), `top_k`, `max_per_meeting`; "perguntar à base": `sql_strong`, `sql_max_rows`, `sql_timeout_s` e as guardas `sql_max_cost_usd`, `sql_max_minutes`, `sql_max_rounds`; interna: `vector_version` (contador que o cache das assinaturas compara) |
| `donate.*` | F5.12: `enabled` (convite para apoiar); internas: `next_at`, `shown`, `donated_at` |
| `ui.*` | `widget_pos`, `widget_size`, `history_geometry`, `meeting_geometry`, `history_filters`, `toast_seconds`, `theme`, `playback_rate`, `meeting_split` (0,58, faixa `0,35..0,75`, `NOW`), `sidebar_collapsed` (`false`, `NOW`) |

## Migrações do `main`
| Versão | O que trouxe |
| --- | --- |
| v1 | tabelas da captura |
| v2 | datas com offset |
| v3 | `meetings.audio_file` |
| v4 | fila, clusters, artefatos, colunas dos perfis |
| v5 | `calib_n`, `cluster_id` |
| v6 | camada de LLM, sementes de preço e de provedores |
| v7 | colunas de `captions` e de `presets`, índice das legendas |
| v8 | base consultável: FTS5 obrigatório, conversas, índice da fila por reunião; tabelas da v1 com linhas são renomeadas para `*_v1` (CP3) |
| v9 | `chat_messages.trace_json`; a primeira com volta (`MAIN_DOWNS[9]`) |
| v10 | `suggestions`, `suggestion_options`, `meetings.goal`; com volta, que apaga as sugestões, as avaliações e os objetivos (só a pedido, CP3) |
| v11 | `suggestion_screens`, `suggestions.screen_summary`, `suggestion_options.screen`; com volta |
| v12 | `meetings.screen_file`, religando as reuniões aos arquivos da tela já na pasta; com volta, que só tira a coluna (os arquivos da tela ficam, CP3, e a ida seguinte religa) |
| v13 | `meetings.minutes_template` (F6.10: modelo de ata por tipo de reunião); com volta (`MAIN_DOWNS[13]`), que remove a coluna preservando as reuniões |
| v14 | tabela `series`, coluna `meetings.series_id` (`ON DELETE SET NULL`) e índice `idx_meetings_series` (F6.11); com volta (`MAIN_DOWNS[14]`) removendo índice, coluna e tabela preservando reuniões |
| v15 | tabela `screen_chapters` (`ON DELETE CASCADE`) e índice `idx_screen_chapters_meeting` (F6.9: miniaturas JPEG dos capítulos visuais); com volta (`MAIN_DOWNS[15]`) removendo índice e tabela |
| v16 | coluna `people.nickname TEXT` (F6.14: "Como chamar / Apelido" opcional); com volta (`MAIN_DOWNS[16]`) removendo a coluna preservando as pessoas |

A volta de uma migração fica em `store/downgrade.py` e roda só pela linha de comando, com o app fechado: `python -m
listener --downgrade <pasta do banco> <versão>`. Os arquivos de áudio têm v1 (tabela) e v2 (datas); os da tela, v1.

## Papéis do `Store`
| Papel | Quem usa | O que pode |
| --- | --- | --- |
| APP | o app | migra e escreve |
| WORKER | os workers e o filho da tela (`--screen`) | escreve no `main` sem migrar; lê o áudio em `mode=ro`, com `mmap_size` de 256 MB; anexa a tela em `mode=rw` sem criar nem migrar (versão velha pede abrir o app), sem mapa de memória |
| READONLY | sondas e leitura | só lê (a tela em `mode=ro`) |

## Job vigente de uma reunião
Para a revisão, a leitura e o trecho de 5 s, vale o job `concluído` mais recente entre `meeting` e `reprocess`; sem
concluído, o ativo. Jobs `llm` nunca contam, e tudo o que escrevem leva o `job_id` do pai.

## O que a LLM lê em "perguntar à base"
Só as visões temporárias em PT-BR de `rag/semantic.py`, numa conexão própria só de leitura (`rag/sandbox.py`). Nunca
`providers`, `settings`, `people.email` e `notes`, `meetings.notes`, os pedidos e respostas guardados de `llm_calls`,
`chat_*` nem o resto da lista de negação. Visão nova, ou coluna nova numa visão, entra no dicionário
(`rag/dictionary.py`) e passa pelo teste da lista de negação.
