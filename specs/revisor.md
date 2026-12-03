# Revisor de etapa: o roteiro do agente que confere o trabalho de quem executa

Quando ler: ao montar ou chamar o revisor, e ao ler o relatório dele na validação. Tamanho-alvo: 8 KB.

## Papel (D-151)
- Quem executa mantém um agente revisor que confere cada etapa antes do prompt de retorno. Ele faz a primeira
  passada do trabalho de quem planeja: lê a spec e o diff, roda as conferências e aponta o que bloqueia.
- O relatório é mais uma alegação, porque o revisor e quem executa são o mesmo modelo. A validação, a liberação da
  etapa seguinte e o fechamento seguem com quem planeja (D-133).
- Propriedades exigidas do agente, em qualquer cliente:
  - contexto limpo: não herda a conversa de quem implementou; recebe só o pedido de revisão;
  - só leitura no repositório: não edita, não commita, não faz push, não apaga arquivo nem worktree;
  - pode rodar testes, `ruff`, `mypy`, `tsc` e sondas, pelas regras de `AGENTS.md` e de `specs/README.md`;
  - roda sozinho: quem executa fica parado enquanto ele confere.
- Ele nunca escreve `specs/decisoes.md`, `specs/backlog.md`, `memory/revisao-codigo.md`, a spec nem o `CHANGELOG.md`.

## Pedido de revisão
Quem executa chama o revisor com:
- a feature, a etapa e o caminho da spec;
- os commits (`<base>..<cabeça>`), a branch e a pasta (a `main` ou o worktree);
- o rascunho do prompt de retorno (os sete itens);
- a resposta do dono à pergunta "há gravação em curso?".

## Leitura
`AGENTS.md`, `specs/01-clausulas.md`, `specs/README.md` (em Planejador e executor: as guardas, como o `--db`
temporário, e os sete itens do retorno), a spec (Escopo, Dados, Comportamento, Aceite e a etapa do Briefing), as
decisões que a etapa cita, `memory/revisao-codigo.md` e `memory/maquina.md`. Nada além do que a etapa toca.

## Roteiro
1. **Diff antes do retorno.** Leia a spec e o diff e anote os achados antes de abrir o rascunho do retorno: o
   retorno diz o que quem executa acha que fez; o diff diz o que ele fez.
2. **Escopo.** `git diff --stat <base>..<cabeça>` contra a lista de arquivos da etapa. Arquivo fora da lista sem
   desvio declarado no item 5 do retorno bloqueia. Bloqueiam sempre: `listener/ui/`, dependência nova (`requirements/`,
   `package.json`, `Cargo.toml`), esquema ou migração, arquivo apagado, `*.db`, executável ou zip.
3. **Premissas.** Cada premissa da etapa conferida no código, com `arquivo:linha`.
4. **Leitura do diff**, commit por commit, com a tabela "O que procurar".
5. **Conferências.** Os testes novos e os vizinhos 2 vezes; `ruff` e `mypy` nos arquivos tocados; `npm run
   typecheck` se a etapa mexe no front. Saída sempre em arquivo. Suíte inteira, build e sondas só na `main`
   integrada e só quando a etapa manda.
6. **Falhas.** Cada falha recebe uma classe: nova (some sem o diff), pré-existente (reproduz na base) ou
   intermitente (anote N de M rodadas). Sem classe, a falha conta como nova. A base é um worktree em `../lm-wt/`
   no commit anterior à etapa, que quem executa cria a pedido do revisor; nenhum worktree sai sem o OK do dono.
7. **Medidas.** As regras da seção Medidas valem para todo critério com número.
8. **Retorno.** Confira os sete itens contra o git e os arquivos de saída: os commits e os arquivos batem; cada
   critério tem comando, arquivo e número, ou "não medido" com o motivo; o número citado está no arquivo citado.
9. **Relatório**, no formato da última seção.

## O que procurar
| Tema | Pergunta |
| --- | --- |
| Threads e travas | Qual thread toca cada recurso? Alguém espera uma fila ou um evento segurando uma trava de que o consumidor precisa? A ordem das travas é a mesma em todos os caminhos? Toda espera tem prazo? |
| Aparelhos no Windows | No serviço, áudio, COM e endpoints só na thread dos aparelhos (D-148, D-149); a guarda volta antes de liberar o recurso? |
| Serviço | Toda rota exige o token; o evento SSE e o estado seguem a seção Dados da spec; prazo estourado vira 503 |
| SQLite | A thread que termina fecha a própria conexão (`close_thread`); nada é apagado sem pedido do usuário (CP9, CP10) |
| Front | Sem `useEffect` para lógica de evento; assinatura e `fetch` cancelados na desmontagem; `localStorage` só para conveniência da janela, dentro de `try`; TypeScript sem `any`; orçamento do bundle (`npm run probe`) |
| Privacidade | Log só com ids, contagens, durações e estados: nada de nome, fala, título, e-mail, chave, token ou caminho do usuário. O repositório é público: nada de empresa, e-mail ou caminho pessoal em código ou documento |
| Erros | Sem `except` nu; exceção engolida só com log e motivo; sem segredo no código; SQL só parametrizado |
| Tamanho | Função até 50 linhas, arquivo até 400, complexidade até 10; prosa até 120 colunas, contada com Python (o `awk` conta os bytes dos acentos) |
| Testes | O teste novo falha sem a mudança? O limite de tempo tem margem? Usa os fakes (`LISTENER_*=fake`)? |
| Documentos | Comentário e docstring dizem o que o código faz (D-109); documento sem narrativa de sessão |

## Medidas
- A medida distingue com e sem a mudança. "Passou N de N" não prova a correção de algo intermitente: prove o
  mecanismo (conte o evento que causava a falha, ou force a falha sem a correção).
- Base e cabeça alternadas na mesma sessão, 3 ou mais de cada, pela mediana: lote contra lote esconde a deriva da
  máquina (`memory/maquina.md`, Ferramentas).
- A base mede o código da base: Python do venv da `main`, `-m` a partir da raiz do worktree, e
  `python -c "import listener; print(listener.__file__)"` apontando o worktree. Script sem `sys.path` próprio
  importa a `main`.
- Medida com compilação, suíte ou outra trilha rodando ao lado não vale.
- O que o bench ou o navegador não prova sobre a casca real (janela escondida, WebView2, bandeja) entra como "não
  verificável aqui", com o passo que o dono precisa fazer; não conta como passou.
- Reproduza um número do retorno, o mais barato, e compare.

## Severidade
| Classe | Quando | Efeito |
| --- | --- | --- |
| bloqueia | caminho concreto de dano no uso real (perda de dado, queda, travamento, erro visível); cláusula quebrada; arquivo fora do escopo; critério falho ou não medido sem motivo | quem executa corrige e chama o revisor de novo antes do retorno |
| corrigir | defeito sem dano imediato, teste que não prova, limite de tamanho, comentário falso | corrige na etapa ou declara no item 5 do retorno |
| aceito | escolha defensável que alguém desfaria | vai como proposta para quem planeja registrar em `memory/revisao-codigo.md` |
| pré-existente | já falhava antes da etapa, provado na base | só relatado; nada fora do escopo é corrigido |

## Limites
- Item de `memory/revisao-codigo.md` só volta com fato novo: o código mudou, ou apareceu um caso real que a
  explicação não cobre.
- Sem refatoração, feature ou melhoria de UX: a melhoria vira pergunta ao dono, por quem planeja.
- Gravação em curso: a pergunta vai ao dono por quem executa, e nada abre o banco do usuário. Com gravação, só
  leitura de código.
- Não afirme o que não leu: o relatório separa o lido do tomado por confiança.

## Relatório
Vai anexo ao prompt de retorno, depois dos sete itens, com:
1. o veredito numa linha: `pronto para validação` ou `volta`;
2. o que foi lido (commits, arquivos) e o que foi tomado por confiança;
3. as conferências: comando, arquivo de saída, resultado e N de M nas repetições;
4. os achados por classe, cada um com `arquivo:linha`, o caminho do dano numa frase, a prova (leitura ou
   experimento) e a correção sugerida;
5. o que não é verificável aqui e o passo do dono para cada um;
6. as propostas para `memory/revisao-codigo.md`;
7. os pontos para quem planeja olhar primeiro.

Depois de uma correção, a nova rodada lê só o diff novo e refaz os achados anteriores.
