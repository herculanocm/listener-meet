# Backlog — estado do projeto e o que fazer agora

Quando ler: sempre. É o único lugar de estado: atualize ao fim de cada sessão e apague o que foi concluído.
Tamanho-alvo: 12 KB.

## Estado (2026-12-27)
- Versão 0.51.0, esquema do banco v16. [F6.32](features/F6.32-catalogo-openai.md) implementada (D-189, U-255).
  [fato] Windows 11, suíte completa com simuladores em 94,52 s, 1.698 aprovados, 9 pulados e 0 falhas.
  O SDK com transporte simulado percorreu 2 páginas. Duas consultas simultâneas compartilharam 1 busca.
  Na sonda da interface com 2 abas, a listagem simulada preservou o rascunho e fez 0 recargas gerais
  e 0 gravações de modelo. Um PUT no serviço temporário invalidou a consulta da outra aba por SSE.
  Ruff, mypy nos dois modos (464 arquivos), TypeScript, build web e sondas f632, f67 e de tamanho
  (271,73 KB de 280 KB) passaram. Revisão independente por etapa sem bloqueios após correções.
- Implementadas [F6.21](features/F6.21-revisoes-da-ata.md),
  [F6.22](features/F6.22-backup-verificavel.md), [F6.23](features/F6.23-memoria-de-projetos.md),
  [F6.24](features/F6.24-contradicoes.md), [F6.25](features/F6.25-radar-de-compromissos.md),
  [F6.26](features/F6.26-cobertura-da-busca.md), [F6.27](features/F6.27-revisao-da-ata.md),
  [F6.28](features/F6.28-produtividade.md), [F6.29](features/F6.29-previa-de-envio.md)
  (D-174, D-177 a D-185, U-245 a U-253) e [F6.31](features/F6.31-faixas-paralelas-no-job-pesado.md)
  (D-186 a D-188): faixas paralelas no job pesado como opção, com o padrão em série.
- Em 27/12, após integrar a F6.31, no Windows 11: suíte completa com 1.669 aprovados, 9 pulados e 1 falha que vinha
  do `origin/main` (o `Tap` falso de `tests/test_win32_devices.py` sem o `_backend` que a D-176 lê), corrigida no teste.
- Em 27/12, a suíte com simuladores teve 1.573 aprovados, 83 pulados e 3 falhas. Corrigida a importação
  de Pillow na prévia, o teste de inicialização e os 12 da F6.29 passaram. As 2 falhas de processos reais
  (`test_is_pid_alive_detects_running_and_exited_subprocess` e
  `test_real_service_subprocess_exits_immediately_when_parent_already_dead`) já ocorriam na 0.48.0 neste Linux.
  Ruff, mypy nos dois modos, TypeScript, build da interface e sondas f69, f610 e f629 passaram.
  A rodada final de regressão com API, capítulos, geração e prévia passou nos 48 testes.
- F6.29. Em 8 quadros sintéticos, o provedor simulado recebeu exatamente os 5 JPEGs autorizados nos modos
  direto e hierárquico, com e sem adiamento. Mudanças de mídia, conteúdo, limite e modelo resultaram em
  0 chamadas, mesmo com memorando de estilo pendente. No Chrome, a sonda confirmou a estimativa variável,
  cancelamento sem pedido, recusa após troca do modelo e veto no cartão pós-gravação do Workspace.
  O POST desatualizado chegou ao serviço. Os pedidos válidos foram interceptados na sonda.
- F6.28. Totais conferidos contra SQL com 2 séries, 2 modelos, 1 chamada sem preço e 0 chamadas novas.
  Conjunto vazio e reprocessamento sem duplicação. Datas impossíveis ficaram fora da média de resolução.
  No Chrome com SQLite temporário e 5 reuniões, o painel cancelou 3 leituras com respostas atrasadas
  e abriu a origem correta. A fila fez 0 consultas por evento de progresso.
- F6.27. Conferidos os 5 alertas, a voz incerta na segunda fala de uma ação e a correção do prazo
  relativo no Markdown após reprocessar. No Chrome, mediana de 98,5 ms entre acionar Exportar e iniciar
  o download simulado em 10 atas. Zero escritas extras durante a exportação e ao cancelar a edição e
  a exportação. A confirmação manual foi testada separadamente. Reprodução simulada.
- F6.26. Com 2 séries, 3 reuniões no recorte e 1 fora, o teste contou 2 transcritas, 2 com texto
  indexado, 1 com vetores, 1 na fila e 1 citada. Reindexar e reabrir preservou a medida e o custo.
  No Chrome, 3 modos e histórico antigo em 2 abas. Abrir os detalhes fez 0 requisições POST.
  A repetição explícita do SQL respeitou os filtros originais.
- F6.25. Em 2 séries e 3 reuniões, 12 origens sem duplicação. O teste de vínculo manteve 12 origens em
  11 grupos. Na sonda separada com 2 janelas do Chrome, alterar o prazo e confirmar uma conclusão deixou
  11 itens em aberto. A reabertura preservou prazo, conclusão e espera. A navegação chegou a 15 segundos
  com reprodução simulada. O filtro de período passou após a correção da virada do dia em UTC.
- F6.24. Em 10 pares rotulados com respostas simuladas, 6 confirmações, 2 rejeições e 2 omissões
  esperadas por falta de diferença ou evidência. Duas origens por sugestão, 0 alterações automáticas.
  No Chrome, 2 janelas sincronizadas, 3 respostas e 2 endereços de áudio conferidos com reprodução simulada.
- Sonda f623 no Chrome com 5 pares em abas independentes. Em 10 reuniões simuladas, 0 omissões de prazo e
  origem. Medianas da navegação automatizada por par, com a série já escolhida, de 175 ms ao abrir o cartão
  e 930 ms ao abrir diretamente as duas reuniões. A medição exclui leitura humana e reprodução física.
- F1 a F3, F5 a F5.16, F5.18, F5.19, F5.25 a F5.28, F6 (Workspace moderno em
  React/Tailwind + serviço local Python `listener/service/` + casca Tauri v2 `ui/src-tauri/` + sonda
  `scripts/tauri_probe.py` em `0.21.0`, `D-126`, `D-127`; Lote W3 de remoção completa de `listener/ui/` e `PySide6`
  fechado em `0.26.0`, `D-155`; otimização de build em `D-156`), F6.1 (`0.19.0`, parte pré/pós-reunião), F6.2
  (`0.20.0`), F6.3 (`0.22.0`, `D-128`, `D-131`, [F6.3-fluidez-e-acabamento.md](features/F6.3-fluidez-e-acabamento.md);
  correção `0.22.1`, `D-132`), F6.4 (`0.22.2`, `D-134` a `D-139`,
  [F6.4-acabamento-para-o-g6.md](features/F6.4-acabamento-para-o-g6.md)), F6.5 (`0.23.0`, `D-140` a `D-147`,
  [F6.5-queda-e-retomada-do-servico.md](features/F6.5-queda-e-retomada-do-servico.md)), F6.6 (`0.24.0`, `D-144`,
  `D-148` a `D-152`, [F6.6-aparelhos-no-servico.md](features/F6.6-aparelhos-no-servico.md)), F6.7 (`0.25.0`, `D-153`,
  `D-154`, `U-220`, `U-221`, [F6.7-workspace-confiavel.md](features/F6.7-workspace-confiavel.md)), F6.8 (`0.28.0`,
  `D-158`, [F6.8-reproducao-da-tela.md](features/F6.8-reproducao-da-tela.md)), F6.12 (`0.29.0`, `D-159`, `U-222`,
  `U-223`, [F6.12-reidentificacao-retroativa-e-saude-de-vozes.md](features/F6.12-reidentificacao-retroativa-e-saude-de-vozes.md)),
  F6.10 (`0.30.0`, `D-160`, `U-224`, [F6.10-modelos-de-ata.md](features/F6.10-modelos-de-ata.md)), F6.11 (`0.31.0`,
  `D-161`, `U-225`, [F6.11-series-e-projetos.md](features/F6.11-series-e-projetos.md)), F6.9 (`0.32.0`, `D-162`,
  `U-226`, `U-227`, [F6.9-capitulos-e-contexto-visual-na-ata.md](features/F6.9-capitulos-e-contexto-visual-na-ata.md)),
  F6.13 (`0.33.0`, `D-163`, `U-228`,
  [F6.13-recorte-e-print-para-compartilhar.md](features/F6.13-recorte-e-print-para-compartilhar.md)), F6.14 (`0.34.0`,
  `D-166`, `D-167`, `U-229`, `U-230`,
  [F6.14-nomes-curtos-apelidos-e-agrupamento.md](features/F6.14-nomes-curtos-apelidos-e-agrupamento.md)), F6.15 (`0.35.0`,
  `D-168`, `U-231`, `U-232`,
  [F6.15-acoes-em-massa-e-exclusao-reunioes.md](features/F6.15-acoes-em-massa-e-exclusao-reunioes.md)), F6.16 (`0.36.0`,
  `D-169`, [F6.16-otimizacao-build-windows.md](features/F6.16-otimizacao-build-windows.md)), F6.17 (`0.37.0`, `D-170`,
  `U-233`, [F6.17-titulo-janela-teams.md](features/F6.17-titulo-janela-teams.md)), F6.18 (`0.38.0`, `D-171`, `U-234` a
  `U-236`, [F6.18-contatos-e-agenda-m365.md](features/F6.18-contatos-e-agenda-m365.md)) e F6.19 (`0.39.0`, `D-173`,
  `U-237` a `U-241`, [F6.19-filas-paralelas-e-estados.md](features/F6.19-filas-paralelas-e-estados.md)) implementadas
  (`CHANGELOG.md`).
  Legenda ao vivo, resumo parcial ao vivo e sugestões ao vivo do que falar foram removidos por decisão do dono na
  `0.27.0` (`D-157`), preservando o esquema SQLite (`CP3`); F7 é futuro.
- O código é a referência (D-109): documento que diverge do código é ajustado ao código.
- Pacote integrado `0.22.2+33991d0` (`listener-meet.exe` Tauri v2 + `listener-meet-core.exe` PyInstaller +
  `build/exe/listener-meet-0.22.2-win64.zip`) gerado no Windows 11 em 2026-12-01 (`D-140`). Histórico de publicação até a versão
  `0.33.5` (`D-164`, fila paralela em prioridade `IDLE`, bootstrap completo em `gerar-exe.bat` com
  `--locked` e `Cargo.lock` íntegro, atualização automática após confirmar vozes e atribuição/reidentificação direta na transcrição).
- Papéis desde 2026-12-01 (`D-133`): quem planeja escreve a spec com o `## Briefing de execução` e valida; quem
  executa implementa uma etapa por vez e devolve o prompt de retorno (`specs/README.md`).
- Sem CI (D-090): os testes rodam na máquina, antes de cada commit.
- Documentação reestruturada em 15/11 (D-108): specs implementadas condensadas, handoff e roteiro de teste apagados.
  A spec F5.22 (GPU) e as specs removidas na `D-157` (`F4`, `F5.17`, `F5.20`, `F5.21`) foram apagadas; o git guarda o
  histórico.
- Na segunda máquina dev (i7-8565U, `memory/maquina.md`), sem modelos, sem chaves, sem Rust/`cargo` e sem PyInstaller:
  na `0.33.5`, a suíte inteira roda com **0 falhas** (`1.419 passed, 11 skipped` com `-p no:qt`).

## Próximos passos
1. Na máquina alvo (Windows 11, Core Ultra 5 235U — `memory/maquina.md`), validar e empacotar após OK explícito do dono
   (`CP13`, roteiro em [F6-playbook-windows.md](features/F6-playbook-windows.md)):
   - Recriar/limpar `.venv` com o novo `requirements/windows.txt` (sem `PySide6`, `shiboken6`, `pytest-qt`) e rodar
     `pytest -q --tudo -n 4 --dist loadgroup` + `cargo test` (em `ui/src-tauri/`).
   - Testar em uso real na casca Tauri/WebView2 os itens de "Verificar no Windows" e `tauri_probe.py --tauri --http
     --sse --shots --recovery`.
   - Após OK explícito do dono, instalar `requirements/build-windows.txt`, gerar `scripts/build_exe.py --zip`, conferir
     `listener-meet-core.exe --probe` (`ok: true`, `pyside6_in_build: false`, `tests_in_build: false`) e validar a
     subida isolada sem `.venv`.
2. D-174. Entregas F6.20 a F6.29 implementadas. Priorizar a validação no Windows conforme o
   [roadmap](roadmap.md). F7 adiada sem data por decisão do dono.

### Propostas de otimização após a leitura da 0.51.0

As constatações são de leitura do código. Os ganhos são hipóteses a medir antes de aprovar uma entrega.
Comparar medianas de pelo menos 3 rodadas intercaladas no Windows, com a mesma base sintética e sem gravação.

1. **Abrir o Workspace com menos leituras.** [fato] `ui/src/shell/useWorkspaceData.ts` busca a fila que
   `listener/service/router.py::_status_payload` já entregou. Também carrega `/api/settings` só para os presets.
   O pacote inclui chaves, prompts, catálogo e espaço em disco. [exp] Usar a fila inicial e obter presets
   sob demanda no Pré-voo. Medir tempo até a primeira interação e bytes recebidos. Meta de 0 leituras extras
   de fila e 0 pacotes completos de configurações na abertura sem entrar em Configurações. Preservar SSE.
2. **Limitar a memória ao navegar entre reuniões.** [fato] `ui/src/lib/useResource.ts` guarda respostas em
   um mapa sem teto. `useMeetingData.ts` cria 5 recursos por reunião e só expulsa o modo alternativo da
   transcrição ao recarregar. [exp] Limitar o cache às 3 reuniões mais recentes, mantendo as abertas.
   Percorrer 30 reuniões longas, medir memória retida, tempo de retorno e número de entradas após coleta.
   Conferir que trocar de reunião não descarta edições nem altera o player.
3. **Acelerar a rolagem do histórico.** [fato] `MeetingsPage.tsx` formata e monta todas as linhas filtradas.
   [exp] Renderizar só as linhas visíveis e uma margem. Medir com 200 e 2.000 reuniões o total de linhas no DOM
   e o tempo p95 entre filtrar e pintar. Preservar seleção em massa, teclado e retorno à posição anterior.
   Incluir? Sim/não (padrão sim, se a medição demonstrar ganho).
4. **Manter o processamento em série como padrão.** [fato] Na D-187, o paralelismo poupou 59 s em 1.319 s
   e mudou parte da transcrição. Medir tempo total, memória e diferenças de palavras nas condições descritas
   na F6.31 antes de propor outra divisão da CPU.

## Verificar no Windows (uso real; os critérios e os números estão no Aceite de cada spec)
Até a F5.15, tudo foi dado por verificado pelo uso real (D-090). Entrega feita fora do Windows acrescenta aqui o que
só o Windows confirma.
- **F6.32 (0.51.0)**. No WebView2 com uma chave autorizada, conferir a disponibilidade dos modelos para
  a conta, a volta do foco após 1 h e a última lista sem rede. Testar geração ou conferir a fatura somente
  com autorização para envio e custo. Os testes automatizados usam transporte simulado.
- **F6.31 (`0.50.0`, `D-186`, `D-187` — faixas paralelas no job pesado, só com `pipeline.parallel_streams > 1`)**:
  o padrão é `1` (em série). Antes de mudar o padrão, medir as faixas nas condições de produção (worker em prioridade
  abaixo do normal, app aberto) contra o job 489 (`2.035 s` em série), e o primeiro job de um worker recém-aberto com
  faixas (carga dos modelos e memória de pico). Medidas e motivo na spec e na D-187; os JSON das medidas ficam em
  `%LOCALAPPDATA%/listener-meet/perf-out/f620/`. O job 495 (reunião de 63 min)
  rodou em faixas no banco real antes da D-187 (diarização `1.726 s`, R `3.135 s`, L `311 s`); atravessou fechamentos
  do app, e o wall dele não serve de medida.
- **F6.29 (0.49.0)**. No Windows 11 e WebView2, testar a prévia com vídeo longo e cancelar durante
  a leitura. Conferir miniaturas e custos nas duas janelas. Verificar o veto na sobreposição pós-gravação,
  reabrir um pedido adiado após mudar o modelo e confirmar a seleção com mídia real. Validar com provedor
  real apenas com autorização do dono para o envio e o custo.
- **F6.28 (0.48.0)**. No Windows 11 e WebView2, medir a latência com uma base real antes de otimizar.
  Trocar filtros e sair do painel durante uma consulta longa. Conferir a interrupção do SQLite ao desconectar,
  o intervalo local nas viradas de dia, os custos por modelo, as amostras de voz e o acesso às origens.
- **F6.27 (0.47.0)**. No Windows 11 e WebView2, medir o tempo de revisão humana e as correções
  necessárias após compartilhar 10 atas reais. Ouvir as falas na saída escolhida, revisar a voz e
  reprocessar. Validar cancelamento e download de Markdown e Word, conferência com duas janelas,
  bloqueio do vídeo por voz pendente e opção de exportar sem conferir se a leitura falhar.
- **F6.26 (0.46.0)**. No Windows 11 e WebView2 com provedor real, conferir SQL, busca por palavras
  e híbrida em 2 séries. Testar filtros de série e pessoa, citações e uma conversa antiga. Após reindexar,
  reabrir o app e conferir que Ver dados mantém a medida e não gera cobrança. Repetir SQL e conferir
  os dados atuais com os filtros da pergunta.
- **F6.25 (0.45.0)**. No Windows 11 e WebView2, ouvir a fala original e a da proposta em Ações.
  Testar duas janelas com a rede desligada, editar um prazo, marcar uma espera, confirmar uma conclusão
  e reiniciar o app. Conferir a contagem global na barra lateral, o dia local e a troca de série.
- **F6.24 (0.44.0)**. No Windows 11 e WebView2, avaliar a precisão em 10 pares rotulados com provedor
  real, em atas curtas e longas. Conferir custo, origem de cada sugestão, omissões e rejeições. Ouvir
  os dois trechos na saída escolhida, iniciar o player principal e testar a interrupção ao gravar.
  Editar uma ata em outra janela e validar a nova revisão, o briefing e a memória.
- **F6.23 (0.43.0)**. No WebView2, comparar 10 reuniões reais com e sem o cartão, medir o tempo para
  localizar prazos e origens e contar omissões. Ouvir as duas falas na saída escolhida e conferir a parada
  ao iniciar gravação. Editar, reprocessar e trocar de série com lacuna. Investigar a navegação rápida entre
  reuniões na mesma aba. No Chrome, a sonda inicial excedeu o tempo de espera ao abrir diretamente a sexta
  reunião nessa sequência. Com uma aba por par, completou os 5 pares.
- **F6.21 e F6.22 (0.41.0 e 0.42.0)**. Em Windows 11 e WebView2, editar uma decisão, responsável e prazo,
  provocar conflito em duas janelas, conferir o briefing, pedir um resumo e reabrir a busca.
  Conferir também a sincronização de título da f67. Fazer backup de uma base de teste com áudio, tela e atas
  em 2 meses, em pasta nova e em pasta vazia NTFS de outro disco. Conferir leitura, cancelamento durante
  cópia grande, erro por falta de espaço, arquivo em uso e recusa de OneDrive. Usar pasta nova em volumes sem
  vínculos físicos. Confirmar a retomada dos eventos após reabrir a tela e a exclusão mútua com a gravação.
- **F6.20 e F6.30 (0.40.0)**. Rodar a suíte completa no Windows 11, incluindo processos reais e testes do
  Core Audio. Validar os seguintes casos com o app nativo.
  - Abrir pelo aviso do Teams 7 minutos após o início marcado, com agenda configurada. Conferir o título ao iniciar,
    no histórico reaberto e após processar. Repetir com janela no navegador, sem agenda e com 2 eventos simultâneos.
  - Confirmar mudo externo e do app em 2 microfones, incluindo troca, falha de seleção, pausa, parada e descarte.
  - Forçar a troca do áudio do app para o sistema e a volta. Confirmar na ilha e no Workspace a retirada do aviso,
    o isolamento da raiz e dos processos auxiliares no proc-tap e os tempos de áudio processado e salvo.
  - Usar tela sintética e provedor de teste para conferir que o resumo com geração de ata e telas desmarcadas
    envia 0 imagens, inclusive na retentativa.
- **F6.19 (`0.39.0`, `D-173`, `U-237` a `U-241` — filas paralelas, vigia de progresso e transições de estado)**:
  gates automatizados confirmados no Windows 11 (2026-12-14) `[fato]`: revisão independente (`research`) com `0`
  pendências após correções `423f32a`, `ruff check .` 0 (incluindo `C901` nos módulos tocados), `mypy` win/linux 0
  (`431` arquivos), `npm run typecheck` e `vite build` 0, `probe.mjs budget` (`270,88 KB <= 280 KB`), `contrast` (`252`
  pares, `0` falhas), `layout 640x480` (`ok: true`), `flows f619` (`ok: true`) e suíte `pytest -q --tudo -n 4`
  (`1.536 passed, 11 skipped`, `0` falhas).
  Falta validar em sessão real com chaves e modelos locais: (a) geração paralela de ata/resumo em duas reuniões
  distintas sem bloqueio mútuo; (b) revisão antecipada de vozes (`U-238`) no meio de uma transcrição longa do Whisper;
  (c) troca de idioma e cancelamento (`U-239`) numa reunião real; (d) ações *"Completar índice"* e *"Reindexar tudo"*
  (`U-241`) sobre a base real com `e5-small`.
- **F6.18 (`0.38.0`, `D-171`, `U-234` a `U-236` — contatos, cargos e agenda M365/.ics/local)**:
  gates automatizados confirmados no Windows 11 (2026-12-10) `[fato]`: `ruff` 0, `mypy` win/linux 0 (`424` arquivos),
  `npm run typecheck` e `vite build` 0, `probe.mjs budget` (`270,88 KB <= 280 KB`), `flows f618`/`f617`/`1i`
  (`ok: true`), DPAPI Win32 round-trip, `log_privacy.py` com `0` vazamentos e `pytest -q --tudo -n 4` (`1.520 passed,
  9 skipped` em `85,71 s`). Falta validar com a conta real do dono: (a) fluxo OAuth PKCE no Entra ID da empresa (ou
  degradação para aviso de Admin Consent caso bloqueado por TI); (b) sincronização real de contatos via Graph ou `.ics`
  / CSV / JSON do Power Automate; (c) pré-preenchimento de **Título** e **Participantes esperados** pela faixa **Agenda
  de hoje** no Pré-voo antes de uma reunião real no Teams.
- **F6.17 (`0.37.0`, `D-170`, `U-233` — sugestão automática do título pela janela do Teams)**:
  gates automatizados confirmados no Windows 11 (2026-12-10) `[fato]`: `ruff check .` 0, `mypy` win/linux 0 (`412`
  arquivos), `npm run typecheck` 0, `npm run build` 0, `probe.mjs budget` (`270,88 KB <= 280 KB`), `flows f617` e `1i`
  (`ok: true`), `all_window_titles_by_pid` (`4,8 ms`), `0` vazamentos de título no log (`log_privacy.py` + `caplog`) e
  `pytest -q --tudo -n 4` (`1.509 passed, 9 skipped` + `test_service_device_queue.py` `1 passed` isolado). Falta
  confirmar no uso real durante uma reunião no New Teams (`ms-teams.exe`): (a) abrir o Pré-voo direto e pelo aviso
  `F5.7` conferindo sugestão correta do título (inclusive com janela de Chat aberta junto); (b) fora de reunião (só
  Chat/Calendário abertos), confirmar que nada é sugerido.
- **F6.16 (`0.36.0`, `D-169` — otimização do build Windows / `gerar-exe.bat`)**:
  validado no Windows 11 (2026-12-09) `[fato]`: (a) build frio `gerar-exe.bat` (`f33e4f1`) `348,4 s` (`pyinstaller 332,1 s`,
  `tauri 82,4 s`, zip `329,0 MB`) vs incremental `gerar-exe.bat --no-zip` em árvore `.dirty` (`2d1a641`) `292,2 s`
  (`pyinstaller 287,3 s`, `tauri 1,5 s` pulando `pip`, `npm ci`, `CLOSURE_PROBE`, `--clean` e `npm run build`), `4.356`
  arquivos / `797,0 MB`, `tauri_mb: 9,9 MB`, `pruned_files: 77` (`0,2 MB`), `metadata_probe_failed: []`; (b) `0` ocorrências
  de `torchcodec` e `pyannote.audio.sample` em `build\exe\logs\pyinstaller.log` e logs isolados em `build\exe\logs\`;
  (c) `preflight` em pasta `sem-git` retornando código `10` (`effective_no_zip: True`) e detecção MSVC via
  `ScopeCppSDK`; (d) `build\exe\dist\listener-meet\listener-meet-core.exe --probe` com `ok: true` (`utf8_mode: 1`,
  `child_utf8_mode: "1"`, `pyside6_in_build: false`, `tests_in_build: false`) e subida isolada `--service` sem `.venv`
  respondendo `200` (`ok: true`) em `/api/status`; (e) suíte Python `1.456 passed, 10 skipped` (`100,44 s`), `ruff` +
  `mypy` + `mypy --platform linux` limpos (`408` arquivos), `cargo test` `21 passed` (`15,50 s`), `npm run typecheck`,
  `build` e sondas `probe.mjs` verdes. Falta apenas uso interativo de `listener-meet.exe` pelo dono (e eventual teste em
  máquina com VS/Build Tools padrão sem `ScopeCppSDK`).
- **F6.15 (`0.35.0`, `D-168`, `U-231`, `U-232` — exclusão rápida e ações em massa na tela Reuniões)**:
  gates automatizados confirmados no Windows 11 (2026-12-09) `[fato]`: `npm run typecheck`, `npm run build`, `probe.mjs`
  (`layout 1100x680`, `700x800`, `640x480` e `flows`, incluindo `f67` com `ConfirmActionModal`) e suíte completa
  `pytest -q --tudo` (`1.456 passed, 10 skipped`) com `Pillow`. Na casca Tauri/WebView2 real, conferir: (a) lixeira rápida por linha na lista **Reuniões**
  abrindo `ConfirmActionModal` com foco inicial em **"Cancelar"** (e o mesmo modal em `⋯ → Excluir reunião` dentro da
  reunião aberta); (b) seleção múltipla (`Shift+Clique`, *"Selecionar todas"*, `Esc`/`Delete`) e barra com combo
  **"Ações em massa"** (*Mover para série*, *Reprocessar*, *Apagar gravação de tela* e *Excluir*); (c) janela avulsa
  `#/meeting/<id>` aberta durante lote fechando apenas quando excluída e sem gerar `GET` em outras reuniões; (d)
  liberação de espaço em disco via `free_pending`.
- **F6.14 (`0.34.0`, `D-166`, `D-167`, `U-229`, `U-230` — nomes curtos consistentes, apelidos e agrupamento na transcrição)**:
  gates automatizados confirmados no Windows 11 (2026-12-09) `[fato]`: `npm run typecheck`, `npm run build`, `probe.mjs`
  (`benches 0b..1k`, `flows 1e..f613`, `layout 1100x680`/`700x800`/`640x480`) e `pytest -q --tudo` (`1.456 passed, 10 skipped`)
  com `PIL`/`av` reais. Na casca Tauri/WebView2 real, conferir: (a) agrupamento
  contínuo na Transcrição + barra de hover em falas continuadas curtas + reset automático do filtro de falante após
  confirmar `Voz N`; (b) Linha do tempo separando homônimos por pessoa e sem duplicar cargo; (c) Ações na reunião com
  dono curto + nome completo no hover (e página global **Ações** com nome completo); (d) campo *"Como chamar / Apelido"*
  em **Pessoas & Vozes** e no `InlineReviewPanel` refletindo na Transcrição, Linha do tempo, Ações e vídeo MP4.
- **Chaves & Provedores — busca na API + Gemini 4 (`D-165`)**: gates automatizados confirmados no Windows 11 (2026-12-09)
  `[fato]`: `npm run typecheck`, `npm run build`, `probe.mjs` e `pytest -q --tudo` (`1.456 passed, 10 skipped`);
  em **Configurações → Chaves & Provedores**, com a chave real do Google Gemini, clicar **"Buscar modelos"** e confirmar
  que toda a lista da API aparece agrupada no combo (incluindo `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`),
  testar a alternância para o fallback **"Digitar ID"** / **"Outro modelo (digitar ID)…"**, rodar **"Testar conexão"**
  e uma geração real com `gemini-4-hydrogen` / `gemini-4-neon` (confirmando `thinking_level`, saída JSON e preços contra
  a fatura).
- **F6.13 (`0.33.0`, `D-163`, recorte de trecho e print da tela para compartilhar)**: na casca Tauri/WebView2 real
  (Windows 11), abrir uma reunião com tela gravada, clicar **"Copiar print"** na aba **Tela** e no modal
  **"Compartilhar trecho"** e colar (`Ctrl+V`) no Teams/Word/Paint para confirmar `ClipboardItem({"image/png"})` sem
  cair no fallback; exportar MP3/MP4 de uma reunião com título acentuado conferindo o nome UTF-8 no diálogo de
  download do WebView2; testar print em gravação `mpeg4` legada e tempo/RAM de recorte MP4 longo (`~10 min`) na máquina
  alvo (Core Ultra 5 235U).
- **F6.9 (`0.32.0`, `D-162`, capítulos visuais da tela e contexto visual na ata)**: na máquina alvo (Core Ultra 5 235U
  com WebView2/Tauri real e provedor de LLM real), abrir a aba **Tela** numa gravação real longa (`~1 h`, `F5.27`),
  conferir tempo da 1ª extração, reabertura imediata em cache, rolagem horizontal + nitidez das miniaturas `480 px` +
  salto sincronizado de áudio/vídeo ao clicar em capítulos (`U-226`), e gerar ata real com *"Incluir telas (até N)"*
  (`U-227`) conferindo aproveitamento dos slides/planilhas nos provedores pagos e controles de `llm.minutes_visual` /
  `llm.minutes_max_images` em **Configurações -> Inteligência (IA)**.
- **F6.11 (`0.31.0`, `D-161`, séries e projetos para reuniões recorrentes)**: na casca Tauri/WebView2 real e com
  provedor de LLM real, criar uma série no Pré-voo (conferindo pré-preenchimento apenas dos campos vazios e glossário
  histórico local), gravar/vincular reuniões na série (inclusive pela janela avulsa), conferir o filtro por série em
  **Reuniões**, **Ações** e **Perguntar à base** (incluindo replay **Ver dados** com `trace.filtros` e SQL sobre a visão
  `series`) e apagar uma série conferindo o desvínculo sem perda das reuniões (`ON DELETE SET NULL`).
- **F6.10 (`0.30.0`, `D-160`, modelos de ata por tipo de reunião)**: com provedor de LLM real (Gemini/OpenAI/Claude) e
  na casca Tauri/WebView2 real, gerar/regenerar a ata de uma reunião transcrita nos modelos *1:1*, *Alinhamento técnico*
  e *Cliente / Comercial*, conferindo aderência ao foco + `minutes.memo`, selo `Modelo: <nome>`, layout em janela
  estreita (`< 760 px`) e edição/restauração em **Configurações -> Prompts -> Ata e ações**.
- **F6.12 (`0.29.0`, `D-159`, re-identificação retroativa e saúde de vozes)**: no banco real e na casca Tauri/WebView2,
  abrir **Pessoas & Vozes → Reaplicar vozes**, clicar **Ouvir** (áudio WAV real de 5 s) e confirmar uma voz retroativa;
  conferir no banco real se os limiares de amostra suspeita (`0,55` / `max(0,48, media - 0,18)` / `+0,05`) não geram
  falsos alertas sobre embeddings reais do pyannote, clicar **Ouvir** e **Invalidar** no selo de amostra suspeita e
  conferir os chips *"Mais parecidas pela voz"* na revisão inline.
- **F6.8 (`0.28.0`, `D-158`, reprodução da tela gravada)**: na casca Tauri/WebView2 real, assistir a uma reunião real
  gravada com tela (`F5.27`, `--screen`, `libx264`, múltiplos pedaços de 60 s e intervalo sem tela) conferindo
  sincronia áudio/vídeo em `1×` e `1,5×`, troca de pedaço, cliques na transcrição, atalhos **Trecho anterior** /
  **Próximo trecho**, **Apagar a tela desta reunião** (aba **Tela** some e volta a **Resumo & Ata**), botão **Tela
  cheia** nativo + saída por botão/`Esc` (inclusive em monitor 125 % / 150 %), aviso de codec `mpeg4` legado orientando
  `Exportar -> Vídeo MP4` (se houver gravação antiga) e ausência de cache em disco no WebView2 (`CP9`).
- **Remoção ao vivo/sugestões (`0.27.0`, `D-157`)**: `cargo test` confirmado em `ui/src-tauri/` (`21 passed`, 2026-12-09 `[fato]`); na máquina alvo, gravar na casca Tauri real
  confirmando que apenas a Ilha abre (sem `drawer`), bandeja/`toast`/`call-prompt` funcionam normalmente, e testar
  `"Preparar busca local"` (`--prepare-rag`) em `Configurações -> Busca & Banco` confirmando progresso SSE, `.ready` e
  `listener-prepare.log` separado de `listener.log`.
- **Lote W3 (`0.26.0`, `D-155`, remoção do PySide6)**: na máquina alvo (Core Ultra 5 235U), `cargo test` (`21 passed`),
  `listener-meet-core.exe --probe` (`ok: true`, `pyside6_in_build: false`, `tests_in_build: false`) e subida isolada de
  `listener-meet-core.exe --service` (`200 ok`) confirmados em 2026-12-09 `[fato]`. Resta testar a subida isolada
  completa da casca `listener-meet.exe` sem `.venv`, validar `scripts/perf/common.py::cpu_mask()`/`pin_p_cores()` na CPU
  híbrida P/E (e opcionalmente `scripts/probe_f527.py --encode --minutes 1`).
- **F6.7 (`0.25.0`, `D-153`, `D-154`, `U-220`, `U-221`)**: na máquina alvo com a casca Tauri/WebView2 real, rodar
  `cargo test` (em `ui/src-tauri/`) e conferir: (a) redimensionamento da ilha ao exibir `IslandActionError` sem cortar
  `"Tentar de novo"` nem vazar transparência; (b) sincronização `<= 1 s` entre janela principal e janela avulsa
  `#/meeting/<id>` via `BroadcastChannel` do WebView2; (c) foco preso (`Tab`/`Shift+Tab`) e `Esc` (sem fechar a janela
  nativa) em `EnrollRangeModal` e `SplitProfileModal` + setas/`Home`/`End` no scrubber em áudio real; (d) janela a
  `~700 px` e rolagem real de transcrição longa (> 200 falas) com o mouse.
- **F6.6 (`0.24.0`, `D-148` a `D-152`, + correção troca de fone/player)**: na máquina alvo, com o dono e o fone físico,
  rodar os itens interativos de `scripts/probe_f66.py` (critério 3: desplugar e replugar o fone gravando 3 min com
  `device_lost` <= 2 s, `device_back` <= 10 s e nenhum buraco > 1 s; plug no critério 4; troca entre 2 microfones no
  critério 5), testar troca de microfone/saída em `ActiveRecordingView` (fora da ilha) e o `toast` U-219 na casca real
  com a ilha escondida; testar troca de fone no `PlayerDock` (`AudioOutputMenu` / `setSinkId` + rebind em `IDLE` via
  `devices.changed`/`devicechange`) e nos 4 previews de voz no WebView2; rodar `scripts/tauri_probe.py --recovery` e
  confirmar com `powercfg /requests` que `SetThreadExecutionState` some ao parar/cancelar uma gravação.
- **F6.5 (`0.23.0`, `D-140` a `D-147`)**: sair do app gravando com a tela ligada deixa a reunião `gravada` (os 30 s e
  os 25 s da parada saem de conta, não de medida); encerrar a casca à força, gravando, deixa a reunião `gravada` e o
  app reabre na pasta (`D-144`).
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
- **F6.1** (três reuniões reais com histórico no banco): cartão de briefing pré-reunião (`U-192`) com `"Sugerir
  objetivo"`, glossário histórico, propostas de reconciliação de ações (`U-193`) na ata/aba Ações e agente "Perguntar à
  base" com aviso lexical (`U-194`).
- **F5.28** (três reuniões reais): MP4 offline em máquina livre (>= 1,8x mais rápido que a base da F5.19/F5.27).
- **F5.27** (três reuniões com tela compartilhada, máquina de referência): o lote 0 num monitor 4K a 150 % (CPU do
  filho e ciclo p95 no `--check`, D-114); o BitBlt com escala dentro do filho; o `--screen` no `.exe` congelado (pipes
  num build `--windowed`, prioridade abaixo do normal no neto); a ilha e os avisos fora do vídeo; o U-183 em até 6 s
  com um monitor desligado; Win+L, UAC e EDR (aviso de falha e volta); a saída do app com a tela gravando; a parada com
  o banco preso por mais de 10 s; a sincronia com um cronômetro lido em voz alta; a planilha legível a 75 % em 1080p; o
  MP4 no player do Windows e no celular; a prévia num 4K; o disco por hora no banco real; "Apagar a tela" devolvendo o
  disco.
- **F5.26**: a guarda com 1 voz pendente numa reunião real (até 2 cliques depois de decidir); a faixa de texto em
  dobro sobre a legenda desenhada no player do Windows e no celular (se dobrar, o padrão da caixa vira desmarcada,
  D-115); o player liga e desliga a faixa.
- **F5.25** (três reuniões revisadas): toda escolha por "Outra pessoa…" sai sem rolar a lista; o tempo de abertura
  no banco real (o plano B da spec, guardar as referências entre aberturas, só se passar de 150 ms).
- **F5.19**: salvar o MP3 e o MP4 de uma reunião processada e abrir no player do Windows e num celular; fechar a
  janela no meio; começar a gravar com uma exportação em curso (a faixa diz "Na espera").
- **F5.18** (com os modelos): o `pausado dentro da janela` em até 13 s no `listener-worker.log`; o worker "Ociosa" no
  Gerenciador de Tarefas durante a gravação; três reuniões reprocessadas; o texto do L numa reunião sem headset com o
  gate de eco; o banco real aberto com `mmap_size` de 256 MB; a primeira varredura do índice migrando os hashes sem
  refazer vetor.
- **F5.16**: uma reunião processada sem o token do Hugging Face.

## Perguntas abertas ao dono (o padrão entre parênteses só vale com a resposta dele)
- F5.19: o .docx loga o caminho inteiro do arquivo salvo, contra a regra de privacidade do log (D-053); o .md e a
  exportação de mídia logam só a pasta (padrão: alinhar o .docx).
- Limpeza: apagar o venv antigo do preparo (F0) e as duas entradas vazias no cache do Hugging Face (padrão: apagar).

## Dívidas técnicas
Reais e pequenas, aceitas por ora. Corrigir ao mexer na área, ou quando aparecerem no uso.

**Captura e áudio**
- A saúde dos canais começa "ok" por até 10 s sem sinal, e o R não avisa antes (D-050).
- A deriva de relógio entre os canais só é medida (P22).
- O eco é medido no "Testar 3 s" e depois de trocar o microfone, não de forma contínua.
- O pedido de saída ambíguo (nome repetido no loopback) não fica no handle. A vigia pode pedir a volta ao app
  de novo a cada mudança de assinatura dos aparelhos.
- Um consumidor do desvio de áudio que lança exceção tira o bloco do consumidor seguinte.
- Dois dispositivos com o mesmo nome caem no índice, com aviso.

**Processamento e perfis de voz**
- `pipeline/estimate.py` só tem chamadores nos testes (o serviço não estima), e o `pipeline.rtf_json` guarda um valor
  fora da curva do job 472 (o sistema suspendeu no meio do job).
- `pipeline/jobbase.py` está no teto de 400 linhas: dividir na próxima mexida.
- O worker pesado carrega o CTranslate2 antes do torch; se aparecer "OMP: Error #15", importar o torch antes.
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
- **Workspace (revisão da F6.3, D-132)**: itens de erro/sync/rascunho/revisão resolvidos na F6.7 (`D-154`); resta
  conferir `MeetingExportMenu` em StrictMode se aparecer sintoma.
- Casca e serviço (D-132): o LRU do áudio conta janelas, não bytes (a 48 kHz passa dos 60 MB); destruir o `toast`
  quando é a última janela fecha o app; se o handshake estoura, só o lançador do venv morre e, com a vigia (D-143), o
  neto segura a trava e o relançamento sai com 75 (só no desenvolvimento); a parada forçada pela casca não deixa rastro
  (a casca não tem log); a parada graciosa espera o `SAVING` até 25 s, com aviso aos 10 s, e depois disso registra o
  erro e fecha o banco por baixo.

**Testes**
- A suíte inteira (`1.370` testes na `0.28.0`, `D-158`) leva ~62 s com `-n 4 --dist loadgroup` na 2ª máquina dev.
- Testes e sondas deixam pastas `listener-*` na pasta temporária: passar os testes para o `tmp_path`.
- O `mypy` sobre `scripts/` (fora do gate do `pyproject`) acusa erros pré-existentes; o `pyproject` não liga o `C901`,
  e o limite de complexidade 10 é só convenção.
- O `tests/hang_guard.py` não cobre o controlador do xdist: worker caído ainda trava a rodada.
- `tauri_probe.py`: erro passageiro `0x800700AA` do WebView2 ao reusar a pasta `wv2` entre as duas sessões (1 vez em
  mais de 35 execuções); se voltar, uma pasta por sessão.
- Serviço, só visto com filhos de teste que caem na hora: na tela, o `EXIT` que chega antes de a sessão ser registrada
  é ignorado (`listener/service/screen_controller.py`).

**Partida do serviço (inventário da F6.5, `D-141`)**
- A partida do serviço ainda não incorpora rotinas legadas que eram do `Controller.start`: adotar o idioma antigo, o
  relatório de órfãos, o aviso de reuniões sem revisão, a limpeza de vínculos com pessoa apagada,
  `local_embed.configure` e o espaço pendente de exclusão.
- `OpenTarget` (`listener/model.py`), `open_command` (`listener/platform/common/process.py`) e `win32/jumplist.py`
  ficaram sem chamador após remover `--open` em `__main__.py` (`D-155`): decidir se a casca Tauri adotará Jump List
  ou se saem em limpeza futura.

**Achados da leitura do código de 2026-12-01, a conferir antes de corrigir**
- Serviço: `POST /api/ask/query` roda o SQL do corpo do pedido na sandbox sem os filtros da pergunta (a interface
  antiga relia a consulta do traço); `target_dir` do backup e `target_path` da exportação não são validados; o corpo
  do `DELETE` não é lido (`keep_names` não chega); campo obrigatório ausente responde 404.
- Casca: fechar a janela principal pode deixar "Abrir Workspace" sem efeito [chute]; os comandos próprios valem para
  todas as janelas.
- Log: a pasta dos modelos e a do banco aparecem em `pipeline/whisper.py`, `llm/local_embed.py` e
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
- Acima de 400 linhas, dividir ao mexer: `capture/recorder.py`, `store/rag.py`,
  `store/core.py`, `platform/win32/platform.py` (599), `tests/test_runner.py` (579), `tests/test_store.py` (837). Perto
  do limite: `rag/agent.py`, `rag/sandbox.py`, `pipeline/worker.py` (400), `service/server.py` (399),
  `ui/scripts/probe.mjs` (399), `service/runtime.py` (398), `pipeline/runner_reprocess.py` (396),
  `store/segments.py` (396), `store/meetings.py` (400), `tests/test_win32_devices.py`.

**Stack**
- CP17: subir o piso e o teto do `requires-python` quando o WhisperX e o torch aceitarem o Python 3.14.
- O lock é só do Windows (`requirements/windows.txt`). Um lock do Linux pede o índice de CPU do torch, porque o do
  PyPI traz CUDA.
