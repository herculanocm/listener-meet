# Backlog — estado do projeto e o que fazer agora

Quando ler: sempre. É o único lugar de estado: atualize ao fim de cada sessão e apague o que foi concluído.
Tamanho-alvo: 12 KB.

## Estado (2026-12-02)
- Versão 0.22.2, esquema do banco v12. F1 a F5.21, F5.25 a F5.28, F6 (base PySide6 `0.18.0` mantida na transição +
  redesign Workspace moderno em React/Tailwind + serviço local Python `listener/service/` + casca Tauri v2
  `ui/src-tauri/` + sonda `scripts/tauri_probe.py` em `0.21.0`, `D-126`, `D-127`), F6.1 (`0.19.0`), F6.2 (`0.20.0`) e
  F6.3 (`0.22.0`, `D-128`, `D-129`, `D-131`, [F6.3-fluidez-e-acabamento.md](features/F6.3-fluidez-e-acabamento.md);
  correção `0.22.1` da revisão independente no Windows, `D-132`) e F6.4 (`0.22.2`, `D-134` a `D-139`,
  [F6.4-acabamento-para-o-g6.md](features/F6.4-acabamento-para-o-g6.md)) implementadas (`CHANGELOG.md`); F7 é futuro.
- A `main` é a referência. O branch `claude/speakers-search-typeahead-a2d9ae` (F5.23, busca ao escolher a pessoa
  na revisão, e F5.24, remoção da legenda ao vivo e das sugestões) foi descartado pelo dono em 15/11 (D-109): a
  legenda ao vivo, a bandeja de legendas, o resumo parcial e as sugestões ao vivo ficam no produto.
- O código é a referência (D-109): documento que diverge do código é ajustado ao código.
- Pacote integrado `0.22.2+33991d0` (`listener-meet.exe` Tauri v2 + `listener-meet-core.exe` PyInstaller +
  `build/exe/listener-meet-0.22.2-win64.zip`) gerado no Windows 11 em 2026-12-01 (`D-140`): 750,6 s, 4.703 arquivos,
  897,4 MB; o `--probe` passou (`build: 33991d0`, `tests_in_build: false`). É o pacote do Gate G6. A `origin/main`
  recebeu tudo até o fechamento da F6.4 (o push é do dono). Antes: pacotes `0.22.1` (`D-132`) e `0.21.0` (`D-127`).
- Papéis desde 2026-12-01 (`D-133`): quem planeja escreve a spec com o `## Briefing de execução` e valida; quem
  executa implementa uma etapa por vez e devolve o prompt de retorno (`specs/README.md`).
- Sem CI (D-090): os testes rodam na máquina, antes de cada commit.
- Documentação reestruturada em 15/11 (D-108): specs implementadas condensadas, handoff e roteiro de teste apagados.
  A spec F5.22 (GPU), que estava suspensa, foi apagada (D-109); a CP14 vale como está.
- A F5.26 e a F5.27 foram feitas numa máquina nova (i7-8565U, `memory/maquina.md`), sem os modelos, sem as chaves e
  sem o PyInstaller: nela, 6 testes falham já no commit de antes da F5.26, com a mesma asserção no fim (3 do
  `test_build_exe`, pelo PyInstaller ausente [fato]; `test_keys_ui` e 2 do `test_llm_request_*` da caixa do parcial,
  pelos modelos do ao vivo ou pelas chaves ausentes [chute]). A régua foi nenhuma falha nova.

## Próximos passos
1. No Windows 11, fechar a F6.3 e a transição da F6 (`D-126`, `D-127`, `D-128`, roteiro de retomada em
   [F6-playbook-windows.md](features/F6-playbook-windows.md)):
   - **Concluídos na F6 (`D-126`, `D-127`)**: Lotes **W0**, **W1** (`W1.1`–`W1.5`), **W2** (`W2.1`–`W2.2`), decisão
     **GO 100 % Tauri v2**, correções pós-teste (fila de vozes `--worker --db` + `QueueWatcher` + `POST /api/queue/kick`,
     transparência real `rgba(0,0,0,0)` + `ResizeObserver` + densidade de layout) e **Lote W3 — empacotamento
     integrado** (`build/exe/dist/listener-meet/listener-meet.exe` + `listener-meet-core.exe` +
     `listener-meet-0.21.0-win64.zip`).
   - **Pendente para a F6.3 e Gate G6**:
     - **Pacote `0.22.2`** gerado e com o `--probe` aprovado (`D-140`): seguir o G6 nele e conferir no uso os
       itens da F6.4 em "Verificar no Windows".
     - Feitos em 2026-12-01 (`D-132`): `cargo test` (12 passam), `tauri_probe.py --tauri --http --sse --shots`
       (critérios 2, 11, 12 e 26 aprovados; o 24 fechou na F6.4, `D-139`), revisão independente e pacote `0.22.1`.
       Falta o `tauri_probe.py --record 1800` (critério 25: grava 30 min de microfone real; rodar com o dono ausente
       da chamada) e o teste à mão do critério 23.
     - **Gate G6**: ~1 semana de uso diário contínuo do `.exe` empacotado sem terminal (Teams/Meet/Zoom,
       fila/ata, revisão, busca, exportação, troca de tema, backup e configurações). Conta no `0.22.2` que o dono
       já usa (`D-144`); os últimos dias passam para o `0.23.0`, gerado com o OK dele quando a F6.5 fechar.
     - **Lote W3 — limpeza final do PySide6 (só após a F6.5, a F6.6 e o OK explícito do dono, `CP13`,
       `D-134`)**: remover `listener/ui/` e
       `PySide6` (`pyproject.toml`, `requirements/windows.txt`), migrar/limpar `121` arquivos de teste dependentes de Qt e
       `17` scripts de sonda (`scripts/build_exe.py` trocar `ICON_PROBE` Qt por `ui/src-tauri/icons/icon.ico`; remover
       bloco `qt()` de `scripts/exe_probe.py`), atualizar `ARCHITECTURE.md`/`CHANGELOG.md` e regerar o `--zip` (redução
       estimada ~150–200 MB `[chute]`).
     - Ver [F6-playbook-windows.md](features/F6-playbook-windows.md) para o roteiro enxuto dessa etapa final.
2. Specs na ordem de execução aceita pelo dono (`D-134`); cada uma traz o briefing por etapas (`D-133`). As
   melhorias U-217 a U-221 estão reservadas nelas e entram no catálogo (`ux-melhorias.md`) com a aprovação de cada uma:
   - **F6.5, aprovada em 2026-12-01**
     ([F6.5-queda-e-retomada-do-servico.md](features/F6.5-queda-e-retomada-do-servico.md), `0.23.0`, `D-140`): no
     Workspace, a reunião de uma queda fica `gravando` para sempre e a casca não relança o serviço. Em execução por
     etapas, com quem executa. Validadas: a correção do teste que travava a suíte e a etapa 0 (`D-141`); os dois
     testes instáveis por ordem e a etapa 1, a partida que recupera com a trava por pasta (`D-142`); a etapa 2,
     a vigia do sidecar e a parada que espera salvar (`D-143`). A seguir: a etapa 3 em quatro trilhas paralelas
     (`D-145`), com o serviço que sai quando a casca morre como Parte C (`D-144`); depois, o fechamento (etapa 4).
   - **F6.6, aprovada em 2026-12-02** ([F6.6-aparelhos-no-servico.md](features/F6.6-aparelhos-no-servico.md),
     `0.24.0`, `D-144`): o serviço não chama a vida dos canais da F5.9. A etapa 0, a sonda no Windows com o dono e
     o fone, corre em paralelo com a etapa 3 da F6.5.
   - **Trilhas abertas (`D-145`, regras em `specs/README.md`)**: `f65-e3-p0`, `f65-e3-pa`, `f65-e3-pb`,
     `f65-e3-pc` e `f66-e0`. A `f65-e3-p0` integra primeiro; as outras, na ordem em que ficarem prontas. As
     medidas da `f65-e3-pb` rodam na `main` depois das quatro da F6.5 integradas e do binário refeito; a sonda da
     `f66-e0`, na `main`, com o dono, sem reunião e sem outra medida em curso.
   - **F6.7, rascunho** ([F6.7-workspace-confiavel.md](features/F6.7-workspace-confiavel.md), `0.25.0`): erro que
     aparece, edição que chega às outras janelas, rascunho que fica, modo estreito, teclado e transcrição longa.
3. Documentos a ajustar ao código (`D-109`), por quem planeja: a tabela de processos e a linha "fila por polling" do
   `ARCHITECTURE.md` (faltam o `--service` e a casca; o Workspace recebe a fila por SSE), o build do `README.md` (só
   cita o PyInstaller), `specs/dados.md` (eventos `llm_*`, `device_change` e `echo_warning`; provedor `local`; chaves
   `detect.*`, `minutes.*` e `donate.*`) e `specs/llm-contrato.md` (`minutes_memo`, `resolved_actions`, o fator do
   áudio na evidência).
4. Conferir no uso real os demais itens em "Verificar no Windows" (`F6.3`, `F6` Tauri v2, `F6.2`, `F6.1`, `F6` PySide6,
   `F5.28` e anteriores) e depois seguir para `F7` (Linux e macOS, `specs/roadmap.md`).

## Verificar no Windows (uso real; os critérios e os números estão no Aceite de cada spec)
Até a F5.15, tudo foi dado por verificado pelo uso real (D-090). Entrega feita fora do Windows acrescenta aqui o que
só o Windows confirma.
- **F6.5 (em execução, `D-141` a `D-143`)**: com o app antigo aberto na pasta real, o serviço registra no log que
  pulou a recuperação (a consulta da trava só foi provada com a plataforma de teste e com um mutex de teste); sair
  do app gravando com a tela ligada deixa a reunião `gravada` (os 30 s e os 25 s da parada saem de conta, não de
  medida); encerrar a casca à força, gravando, deixa a reunião `gravada` e o app reabre na pasta (`D-144`).
- **F6.4 (`0.22.2`, `D-134` a `D-139`)**: os doze critérios foram medidos pelas sondas em 2026-12-01, no código da
  `main`. Falta no uso real, no pacote `0.22.2`: uma ata, um chat ou uma exportação longa terminando sem erro de
  prazo; a tela de conexão guardando o que foi digitado quando o serviço demora; o Pré-voo abrindo com a legenda, o
  resumo parcial e as sugestões como estão salvos nas Configurações.
- **F6.3 (`0.22.1`, `D-128`, `D-129`, `D-131`, `D-132`)**: medido em 2026-12-01 com `tauri_probe.py` no binário
  `0.22.1`: critério 2 (`/api/status` 2ª e 10ª em `2,33`/`2,0` ms), 11 e 12 (`sse_subscribers: 1` com principal, ilha
  e drawer; `fetch` p95 `0,64` ms: o `BroadcastChannel` cruza as janelas no WebView2, o portão da Onda 0 passa), 24
  (fechado na F6.4: abertura sem regressão e RAM com a causa nomeada, `D-139`; CPU dos overlays `+1,09 %`; flags
  Win32 ok) e 26 (0 quadros claros, luma máx. `10,7 %`). `ui_probe.py` no Windows: critérios 1, 3 a 5 e 7 a 10
  dentro do alvo (o 8 e o 10 medidos na F6.4); critério 13 entre 95 e 188 ms (mediana `161` ms, alvo 150). O
  `listener-meet-core.exe` parado: 916,5 MB comprometidos e 110,7 MB residentes, sem `torch`, `ctranslate2` nem
  `onnxruntime` carregados [fato]. Falta no uso real: critério 25 (`--record 1800`), critério 23 à mão (sair
  gravando pela bandeja e pelo X), Mica e barra de título seguindo o tema, o `toast` reaparecendo com o aviso certo
  (D-132), áudio e seek no `<audio>` do WebView2, legenda nascendo desligada e o Gate G6.
- **F6 (D-126, Workspace moderno + Tauri v2)**: após habilitar `--features custom-protocol`, corrigir o lançamento dos
  workers na fila (`--worker --db`, `QueueWatcher` SSE, retomada pós-`AppState.IDLE` e `POST /api/queue/kick`), eliminar
  o fundo opaco/espaço vazio nas janelas (`main 1100×680`, overlays transparentes `rgba(0,0,0,0)` sem `.shadow` e
  auto-ajustados via `ResizeObserver` em `364×127`, `384×340` e `364×197`) e validar em sessão interativa no Windows 11:
  abertura a frio em `839,8 ms` (mediana de 5, meta ≤ 2,0 s), RAM parada em `159,7 MB` Private WS (`217,1 MB` com
  `island` + `drawer`, meta ≤ 220 MB), flags Win32 `WDA_EXCLUDEFROMCAPTURE` + `WS_EX_NOACTIVATE` + `WS_EX_TOOLWINDOW`,
  delta de CPU dos overlays parados `+0,78 %` de 1 núcleo, gravação real (~36,3 s) com `--live` e overlays automáticos
  a `0,0 %` de delta UI + spawn automático de `--worker --db`, `--selftest --seconds 5` limpo, e `win_probe.py tela` na
  sessão interativa do dono aprovado em `Monitor 1 · 1920 x 1200` (`estado: "enviada"`, `print_ms: 70,1`,
  `preparo_ms: 209,3`, `71 kB`, exclusão `9216 -> 0` px, `dpi_thread: PMv2`). **Empacotamento integrado `0.21.0+675e04c`
  concluído** (`scripts/build_exe.py --zip`: `1.137,1 s`, `4.703` arquivos / `897,0 MB`, `listener-meet.exe` `9,7 MB` +
  `listener-meet-core.exe` `72,7 MB` + `listener-meet-0.21.0-win64.zip` `352,3 MB`, `metadata_probe_failed: []`),
  `listener-meet-core.exe --probe` aprovado (`ok: true`, `build: "675e04c"`, `tests_in_build: false`, `qt.jpeg: true`) e
  subida isolada do `listener-meet.exe` empacotado aprovada (`1.159,7 ms` pós-aquecimento / `4.930,8 ms` 1º arranque,
  HTTP `200` `/api/status`, sidecar `listener-meet-core.exe`, `logs/listener.log` `1.573 B`). Resta apenas validar este
  pacote `.exe` no uso diário contínuo (~1 semana, Gate G6) antes do OK explícito para remover `listener/ui/` (PySide6).
- **F6.2** (uso real após edições humanas e reunião com provedor de áudio): após 3 edições de ata/título/ação
  descartada, conferir atualização de `minutes.memo`, promoção em 1 clique em `Prompts -> Ata` (`U-195`) e segunda
  opinião por áudio em clusters pendentes (`CP11`) + bloco `identity` no `--check`.
- **F6.1** (três reuniões reais com histórico no banco): Micro-RAG local ao vivo trazendo trechos `[R<id> dd/mm/aaaa]`
  relevantes sem atrasar a 1ª opção; dossiê vivo atualizando ao reconhecer novos falantes; `"Me situar"` cobrindo o
  início sem parcial; cartão de briefing pré-reunião (`U-192`) com `"Sugerir objetivo"`; resumos de tela e propostas de
  reconciliação de ações (`U-193`) na ata/aba Ações; agente "Perguntar à base" com aviso lexical (`U-194`).
- **F6 (PySide6, 0.18.0 — uso diário sem terminal até a troca para Tauri v2, G6)**: `MainWindow` com navegação Fluent
  (`Gravar`, `Histórico`, `Perfis`, `Configurações`) e indicador vivo da fila; `WarmupPane` a 150 % DPI com `"Gravar"`
  sempre visível; tema claro/escuro manual em tempo real (`U-014`); backup online e mover banco com progresso
  (`U-010`); `ProfilesPage` (cartão Você, amostras tocáveis, `EMBED_RANGE`, mesclar, separar, apagar mantendo/removendo
  nomes e "Vozes desconhecidas" `U-007`); reunião aberta com aba `Vozes`, scrubber clicável, velocidade `1x`–`2x`
  (qualidade do áudio WSOLA) e `Ctrl+F`.
- **F5.28** (três reuniões reais): 1ª sugestão no Claude sem os 4,0 s de import frio após 5 s de gravação; `U-185`,
  `U-186` e `U-187` ("Legendas | Parcial" e "Direcionar" na bandeja fora da captura); `MarkerPopup` fora da captura e
  dentro do monitor; MP4 offline em máquina livre (>= 1,8x mais rápido que a base da F5.19/F5.27).
- **F5.27** (três reuniões com tela compartilhada, máquina de referência): o lote 0 num monitor 4K a 150 % (CPU do
  filho e ciclo p95 no `--check`) e o atraso p95 da legenda ao vivo com a tela gravando (D-114); o BitBlt com escala
  dentro do filho; o `--screen` no `.exe` congelado (pipes num build `--windowed`, a prioridade abaixo do normal no
  neto); o widget e o menu fora do vídeo; o U-183 em até 6 s com um monitor desligado; Win+L, UAC e EDR (o aviso de
  falha e a volta); a saída do app com a tela gravando; a parada com o banco preso por mais de 10 s; a sincronia com
  um cronômetro lido em voz alta; a planilha legível a 75 % em 1080p; o MP4 no player do Windows e no celular; o
  "Antes de gravar" com a tela ligada no notebook a 150 % (629 px com a faixa "Falta configurar", o "Gravar" pode
  sair da tela); a prévia num 4K; o menu do widget e o foco ao fechar; o caminho A-34 (a exclusão da captura
  falhando); o disco por hora no banco real; "Apagar a tela" devolvendo o disco.
- **F5.26**: a guarda com 1 voz pendente numa reunião real (até 2 cliques depois de decidir); a faixa de texto em
  dobro sobre a legenda desenhada no player do Windows e no celular (se dobrar, o padrão da caixa vira desmarcada,
  D-115); o player liga e desliga a faixa.
- **F5.25** (três reuniões revisadas): toda escolha por "Outra pessoa…" sai sem rolar a lista; o tempo de abertura
  no banco real (o plano B da spec, guardar as referências entre aberturas, só se passar de 150 ms).
- **F5.21** (três reuniões com a tela compartilhada): `scripts/win_probe.py shots` nos temas claro e escuro, com as
  fotos `f521-*` sem `cortados` nem `pequenos`, e a linha `f521_tempos`; `scripts/win_probe.py tela` nos monitores
  reais (tempos do print e do preparo, a janela excluída da captura, a janela de outro processo por cima em preto, o
  contexto de DPI) e `tela --guardar PASTA` com uma planilha no 4K, para julgar se o texto pequeno se lê; a janela da
  reunião achada no Teams novo, no Zoom e no Meet do Chrome, também com a fonte "sistema inteiro"; monitores com
  escalas diferentes; o conteúdo protegido, que não vai, e o slide escuro, que vai; o atalho `ctrl+alt+shift+t`; a
  primeira opção com a tela nos três provedores; o bloco `screen` do `--check`; o Teams compartilhando a tela sem a
  miniatura nem a janela maior.
- **F5.20** (três reuniões com headset): `win_probe.py shots` com as fotos `f520-*` e a linha `f520_tempos`; o Teams
  compartilhando a tela sem o cartão nem os popups; os cliques no cartão sem tirar o foco do app de reunião; o atalho
  `ctrl+alt+shift+d`; a primeira opção com a LLM real no Gemini (JSON em streaming) e numa família do Claude de
  ferramenta forçada; os números do `--check` (parcela útil, evidência, compactação, custo por pedido); o memorando
  depois de 10 avaliações.
- **F5.19**: salvar o MP3 e o MP4 de uma reunião processada e abrir no player do Windows e num celular; fechar a
  janela no meio; começar a gravar com uma exportação em curso (a faixa diz "Na espera").
- **F5.18** (com os modelos): o `pausado dentro da janela` em até 13 s no `listener-worker.log`; o worker "Ociosa" no
  Gerenciador de Tarefas durante a gravação e o filho `--live` em "Normal"; três reuniões reprocessadas; o texto do L
  numa reunião sem headset com o gate de eco; o atraso p95 do R com o nome sobreposto; o banco real aberto com
  `mmap_size` de 256 MB; a primeira varredura do índice migrando os hashes sem refazer vetor.
- **F5.17**: a bandeja aberta, recolhida, fechada e reaberta numa reunião; a roda do mouse, as dicas e o clique
  direito; o Teams compartilhando a tela sem a bandeja; dois monitores com escalas diferentes.
- **F5.16**: uma reunião processada sem o token do Hugging Face.
- **`.exe` 0.14.0**: a sonda `--probe`.

## Perguntas abertas ao dono (o padrão entre parênteses só vale com a resposta dele)
- F5.21: as miniaturas da aba "Sugestões" ficam na janela da reunião, que aparece na captura quando é compartilhada
  (padrão: ficam, como o resto da reunião; a cópia maior abre fora da captura).
- F5.19: o .docx loga o caminho inteiro do arquivo salvo, contra a regra de privacidade do log (D-053); o .md e a
  exportação de mídia logam só a pasta (padrão: alinhar o .docx).
- Limpeza: apagar o venv antigo do preparo (F0) e as duas entradas vazias no cache do Hugging Face (padrão: apagar).

## Dívidas técnicas
Reais e pequenas, aceitas por ora. Corrigir ao mexer na área, ou quando aparecerem no uso.

**Captura e áudio**
- A morte da thread de trabalho da captura não marca a reunião.
- A saúde dos canais começa "ok" por até 10 s sem sinal, e o R não avisa antes (D-050).
- A deriva de relógio entre os canais só é medida (P22).
- O eco é medido no "Testar 3 s" e depois de trocar o microfone, não de forma contínua. O ao vivo usa o limiar do
  aviso (`capture.echo_corr_min`, 0,25): calibrar se o eco vazar sem headset.
- O loopback por processo cai calado no sistema inteiro em caminhos de falha (`is_process_specific()` diz quando) e
  somaria o sistema inteiro no canal do app sem aviso; o pedido de saída ambíguo (nome repetido no loopback) não fica
  no handle; a vigia pode pedir a volta ao app de novo a cada mudança de assinatura dos aparelhos.
- Um consumidor do desvio de áudio que lança exceção tira o bloco do consumidor seguinte.
- Dois dispositivos com o mesmo nome caem no índice, com aviso.

**Processamento e perfis de voz**
- O worker pesado carrega o CTranslate2 antes do torch; se aparecer "OMP: Error #15", importar o torch antes, como o
  ao vivo faz.
- Durante um reprocessamento, a revisão mostra o job concluído anterior.
- Dois workers leves podem nascer no mesmo segundo (D-056): o segundo não acha job e sai. Inofensivo.
- No preset de sala, `R/SPK_0` e `L/SPK_0` chegam à identidade com o mesmo rótulo, e só um recebe a sugestão.
  Proposta: o canal no rótulo e a busca por (canal, rótulo).
- Quem junta 5 notas de grupo passa a exigir ~0,75 de similaridade (F5.15). Se gente conhecida começar a cair em
  pendente, a variante do limiar só global está a uma constante.
- Desfazer a voz transportada de um reprocessamento não acha o vetor (D-078).

**LLM e busca**
- O chat em streaming não tem retentativa antes do primeiro pedaço, e o cancelado é gravado como `OK` sem custo.
- Corridas de leitura e escrita fora da transação, com janela abaixo de 1 ms: a sugestão da LLM num cluster
  recém-confirmado, a ação superada que volta e o `upsert_me`.
- O preparo do ao vivo não tem prazo no `repo_info` nem Cancelar.
- "Perguntar à base": o `--downgrade` com o app aberto faz o chat falhar até reabrir (nada se perde); a
  `memory_rss` do Windows mede o working set, que o sistema pode encolher.
- Os preços da geração 3 do Gemini não estão nas sementes: a estimativa usa os da 2.5 [chute]. Conferir com a fatura
  e cadastrar em Configurações.
- Adiados na F5.18, sem medida nova: afinidade de núcleos, memória do e5 local, laço asyncio persistente no app e
  `semantic.build`. Voltam se o e5 virar o embedder ativo.
- `NetworkConfig.verify()` não tem chamador; `run_global_chat` só é chamado pelos testes desde a F5.10.
- Dez cópias de `title or title_llm` poderiam usar `effective_title`.
- Em "perguntar à base", cada rodada paga os resultados acumulados: o `cache_prefix` só marca a primeira mensagem.
- A estimativa de custo da ata usa 250 tokens por minuto e 20 caracteres por fala [chute]: calibrar no banco real.
- O anexo do áudio (`Core.attach`) dentro de `transaction()` ou `snapshot()` tem o problema achado no da tela: o
  `PRAGMA` do anexo falha ali, e a fila não desanexa ninguém. O da tela recusa; o do áudio não mexeu.

**Interface**
- O aviso "banco não responde há N s" exagera o tempo (`pending_since`).
- Num Windows sem a exclusão da captura de tela, o aviso de reunião sem gravação só muda a dica e o menu da bandeja.
  Proposta: um selo no ícone enquanto houver chamada pendente.
- Se a interface atrasar durante uma exportação de mídia, o plano B é exportar num processo filho. Uma pasta de
  rede lenta como destino segura a saída do app.
- O título sublinhado (setext) do Markdown não é lido na exportação para .docx.
- A falha fora do esquema numa tarefa automática não oferece "Restaurar o prompt padrão" na reunião, só na página.
- Pegar a trava da instância única antes dos imports pesados cortaria ~1 s do clique no ícone fixado.
- Acessibilidade: o medidor e a linha do tempo não têm leitor de tela.
- Os textos são fixos em pt-BR (`specs/roadmap.md`).
- No log, o "Windows fatal exception: code 0x8001010d" é o faulthandler registrando uma exceção COM já tratada: ruído.
- Workspace (revisão da F6.3, D-132): as listas de troca de aparelho congelam durante a gravação; o
  `.catch(() => {})` de "Gravar agora", tema, velocidade e Split não mostra erro; excluir outra reunião recarrega a
  aberta; o `MeetingExportMenu` pode vazar um ouvinte no StrictMode; "Concluir revisão" e "É X" são dois primários.
- Casca e serviço (D-132): o LRU do áudio conta janelas, não bytes (a 48 kHz passa dos 60 MB); o snapshot da gravação
  lê os BLOBs das miniaturas só para montar `thumb_url`; destruir o `toast` quando é a última janela fecha o app; se o
  handshake estoura, só o lançador do venv morre e, com a vigia (D-143), o neto segura a trava e o relançamento sai
  com 75 (só no desenvolvimento); a parada forçada pela casca não deixa rastro (a casca não tem log); a parada
  graciosa espera o `SAVING` até 25 s, com aviso aos 10 s, e depois disso registra o erro e fecha o banco por baixo.

**Testes**
- Instáveis sob carga, passam sozinhos: dois testes de `test_call_watch.py`
  (`test_failures_degrade_with_one_warning_and_recover_with_one_info` e
  `test_the_app_exits_with_code_0_with_the_sensor_stuck_in_the_audio_system`) e, uma vez,
  `test_rag_ui.py::test_the_system_loopback_never_opens_with_the_player_playing`.
- A suíte inteira leva ~140 s com `-n 4 --dist loadgroup` e a rápida ~62 s (a meta era 8 s); mais processos pioram
  numa máquina com 2 núcleos de desempenho.
- Testes e sondas deixam pastas `listener-*` na pasta temporária: passar os testes para o `tmp_path`.
- O `mypy` sobre `scripts/` (fora do gate do `pyproject`) acusa 54 erros; o `pyproject` não liga o `C901`, e o limite
  de complexidade 10 é só convenção.
- Testes do PySide6 antigo, a conferir só se voltarem a falhar (`D-141`): dez criam o `Controller` sem
  `emergency_stop()` nem `quit()` (`test_about_ui`, `test_call_watch`, `test_devices_panel`, três do
  `test_donate_ui`, `test_instance`, `test_rag_local_ui`, `test_screen_ui`, `test_suggest_ui`);
  `test_llm_request_ui.py` grava com provedor pronto e sem `LISTENER_LLM=fake`, o que importaria o SDK real se o ao
  vivo nascesse ligado. O `tests/hang_guard.py` não cobre o controlador do xdist: worker caído ainda trava a rodada.
- `tauri_probe.py`: erro passageiro `0x800700AA` do WebView2 ao reusar a pasta `wv2` entre as duas sessões (1 vez em
  mais de 35 execuções); se voltar, uma pasta por sessão.
- `npm run probe` (o `all`) aborta no bench `1f` quando a montagem de 3.000 falas passa de 150 ms (critério 13 da
  F6.3, previsto na F6.7) e não roda o resto: até lá, usar os subcomandos.
- Serviço, só visto com filhos de teste, que caem na hora: se o ao vivo relançado cai antes de `_spawn_live`
  terminar, o estado volta a `starting` depois do `crashed` (`listener/service/live_controller.py`); na tela, o
  `EXIT` que chega antes de a sessão ser registrada é ignorado (`listener/service/screen_controller.py`).

**Partida do serviço e convivência com o app antigo (inventário da F6.5, `D-141`)**
- A partida do serviço não faz o que `Controller.start` faz e a F6.5 não traz: adotar o idioma antigo, o relatório
  de órfãos, o aviso de reuniões sem revisão, a limpeza de vínculos com pessoa apagada, `local_embed.configure`, a
  varredura do índice e o espaço pendente de exclusão.
- O app antigo, ao abrir, marca como interrompida a gravação que o serviço faz na mesma pasta: a correção pede
  `listener/ui/` e some com a remoção do PySide6. Até lá, não abrir o app antigo com o Workspace gravando.

**Achados da leitura do código de 2026-12-01, a conferir antes de corrigir**
- Serviço: `POST /api/ask/query` roda o SQL do corpo do pedido na sandbox sem os filtros da pergunta (a interface
  antiga relia a consulta do traço); `target_dir` do backup e `target_path` da exportação não são validados; o corpo
  do `DELETE` não é lido (`keep_names` não chega); campo obrigatório ausente responde 404.
- Casca: fechar a janela principal pode deixar "Abrir Workspace" sem efeito [chute]; os comandos próprios valem para
  todas as janelas.
- Pipeline: no reprocessamento, a voz `ignorada` ou mesclada transportada para um cluster novo `auto` não limpa a
  pessoa já gravada nos segmentos [chute]; o heartbeat bate sem olhar o progresso; sem chave ao fim do job, as
  tarefas automáticas da LLM não rodam sozinhas depois.
- Log: a pasta dos modelos e a do banco aparecem em `pipeline/whisper.py`, `live/proc.py`, `llm/local_embed.py` e
  `llm/local_prepare.py`, contra a regra de privacidade.
- CP15: `media/pil_frames.py` tem o caminho das fontes do Windows fora de `listener/platform/`.
- A versão mora em quatro lugares sem sincronia (`listener/__init__.py`, `ui/package.json`, `tauri.conf.json`,
  `Cargo.toml`); `test_service_queue_worker.py` e `test_screen_child.py` lançam subprocesso real na suíte rápida.

**Hipóteses por confirmar no uso [chute]**
- O Teams pré-aquecendo o microfone dispararia o aviso de reunião ao abrir; o Teams no mudo, fechando o microfone,
  perderia o aviso. Os títulos do Teams e do Zoom no navegador não foram medidos.
- Uma saída de 6 ou 8 canais pode cair em "sem sinal".
- O SmartScreen pode barrar um build local do `.exe`.
- Se o atalho fixado na barra não levar o AppUserModelID, o Jump List pede um atalho no menu Iniciar.
- Claude: o esquema com nulo como lista de tipos pode ser recusado (a correção prevista é traduzir para `anyOf`); a
  ata no modelo forte pode passar do prazo de 240 s; conta nova pode pedir `llm.max_parallel` em 1.
- O EDR pode bloquear o print da tela (BitBlt); o texto pequeno de uma planilha em 4K, reduzido a 1.600 px, pode não
  se ler.

**Tamanho do código**
- Acima de 400 linhas, dividir ao mexer: `ui/controller.py`, `live/proc.py`, `ui/player.py`, `capture/recorder.py`,
  `pipeline/llm_steps.py`, `store/rag.py`, `ui/warmup.py` (555), `store/core.py`. Perto do limite: `rag/agent.py`,
  `ui/history_ask.py`, `rag/sandbox.py`, `tests/test_win32_devices.py`, `ui/screen_rec_host.py` (400),
  `platform/base.py` (397), `ui/media_save.py` (387, com `save_video` em 47 linhas).
  Funções longas: `MeetingWindow.__init__` (~88 linhas) e `ProviderTab.__init__` (68).

**Stack**
- CP17: subir o piso e o teto do `requires-python` quando o WhisperX e o torch aceitarem o Python 3.14.
- O lock é só do Windows (`requirements/windows.txt`). Um lock do Linux pede o índice de CPU do torch, porque o do
  PyPI traz CUDA.
