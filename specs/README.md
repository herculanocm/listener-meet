# specs/ — como a documentação funciona

Quando ler: antes de escrever ou alterar qualquer documento. Tamanho-alvo: 8 KB.

## Arquivos
| Arquivo | Dono único de |
| --- | --- |
| `01-clausulas.md` | cláusulas CP1 a CP17 e o fluxo LLM + pyannote (CP11) |
| `decisoes.md` | decisões D-nnn, perguntas abertas P-nn e medições de referência |
| `backlog.md` | estado do projeto: pendências, perguntas ao dono, dívidas técnicas |
| `roadmap.md` | o que vem pela frente e os gates |
| `dados.md` | modelo de dados (tabelas, migrações, chaves de configuração) |
| `llm-contrato.md` | desenho técnico da camada de LLM |
| `ux-melhorias.md` | catálogo das melhorias de UX (U-nnn) |
| `features/F<n>-<nome>.md` | uma spec por entrega |
| `revisor.md` | o roteiro do agente que revisa cada etapa antes do prompt de retorno (D-151) |

Fora desta pasta: `AGENTS.md` (regras e comandos), `ARCHITECTURE.md` (camadas, processos, logs), `CHANGELOG.md`
(o que cada versão entregou) e `memory/` (fatos do ambiente e achados de revisão já decididos).

## Ciclo de vida de uma spec
`rascunho` (pode ter perguntas) → `em revisão` (o dono lendo) → `aprovada` (libera o código, CP13) → `implementada`
(o código faz o que a spec diz, e a spec é condensada). Mudou o contrato de uma spec aprovada? Ela volta para
`em revisão` e o código espera. Reescrever o texto sem mudar o contrato não reabre a aprovação. Cada transição
importante fecha com um commit (CP16).

## Modelo de spec nova (seções obrigatórias, nesta ordem)
Cabeçalho: `Status · Aprovada em · CPs` e a linha `Quando ler / Tamanho-alvo`.
| Seção | Conteúdo |
| --- | --- |
| `## Objetivo` | uma frase: o que o usuário consegue fazer |
| `## Escopo` | itens verificáveis |
| `## Fora de escopo` | o que alguém esperaria e não entra |
| `## Cláusulas` | uma linha por CP envolvida: como a spec a cumpre |
| `## Interface` | telas, estados, atalhos; cada melhoria como `U-nnn ... incluir? sim/não` |
| `## Dados` | só o que muda em relação a `dados.md` |
| `## Comportamento` | passo a passo; erros; pausar, cancelar, perder dispositivo, ficar sem rede |
| `## Aceite` | critérios com número e como medir, em uso real |
| `## Riscos` | cada um com a mitigação |
| `## Perguntas` | cada uma com o padrão assumido |
| `## Briefing de execução` | o prompt do executor, por etapa (seção "Planejador e executor") |

## Modelo de spec implementada (a forma condensada, de 4 a 9 KB)
Ao fechar a entrega, a spec é reescrita para o contrato vigente: o que uma pessoa ou LLM que nunca viu o projeto
precisa para mexer na feature sem quebrar uma regra.
Cabeçalho: `Status: implementada · Versão · Aprovada em · Decisões · CPs` e a linha `Quando ler / Tamanho-alvo`.
| Seção | Conteúdo |
| --- | --- |
| `## Objetivo` | uma frase |
| `## Comportamento` | o que o produto faz hoje: regras, padrões e limites com número, chaves de configuração, bordas |
| `## Interface` | telas, estados, textos-chave, atalhos; melhorias pelo ID (U-nnn) |
| `## Dados` | tabelas, colunas, migração e chaves de `settings` que a feature criou ou mudou |
| `## Código` | módulos e testes principais, um por linha, com o papel |
| `## Invariantes` | o que uma mudança futura não pode quebrar, com o motivo em uma oração |
| `## Fora de escopo` | fronteiras que ainda valem |
| `## Aceite` | critérios com número e como medir |

Saem da spec implementada: lotes, briefing de implementação, listas de testes, perguntas já respondidas, achados de
revisão aplicados, medições de uma sessão e qualquer estado. O histórico é o git.

## Planejador e executor (D-133)
Quem planeja escreve a spec, valida e fecha; quem executa implementa. A spec é o prompt do executor: enquanto não está
`implementada`, ela leva a seção `## Briefing de execução`, que sai na condensação.

O briefing traz, nesta ordem:
- **Portão.** Só executa com o status `aprovada` (CP13). Uma etapa por vez por feature; a seguinte espera a
  validação de todas as partes da atual. Partes e features sem arquivo em comum correm em paralelo, em trilhas.
- **Leitura.** O que ler antes, além de `AGENTS.md`, `01-clausulas.md`, `backlog.md` e `memory/maquina.md`.
- **Limites.** Só os arquivos da etapa. Nada de push, executável, zip, dependência, esquema, `listener/ui/` nem
  arquivo apagado fora do que a spec manda. Na dúvida, ou se uma premissa não bate com o código, pare e devolva.
- **Etapas.** Cada uma com a entrega, os arquivos, as premissas a conferir antes de editar, os critérios de aceite
  que ela fecha e o que fica de fora. Um commit por etapa ou parte (CP16), em PT-BR, citando a feature.

Guardas que valem em todo briefing, aprendidas na F6.4:
- Todo serviço que o executor sobe, em teste, sonda ou à mão, leva `--db` numa pasta temporária: sem ele, o serviço
  abre o banco do usuário.
- Num worktree, a sonda roda da raiz daquela árvore, com `LISTENER_PYTHON` no Python do venv da `main`; cada medida
  devolve a prova do código medido (a versão que respondeu e a data do binário).
- Ao subir a versão, os locks mudam só nas linhas da versão, à mão; nenhum é regenerado.
- A suíte inteira roda com vigia: sem saída nova por 5 minutos, o executor encerra a própria árvore do `pytest` e
  relata o teste em que parou.
- Antes de suíte, sonda ou compilação, o executor pergunta ao dono se há gravação em curso.

O executor encerra cada etapa devolvendo o **prompt de retorno**, um bloco de texto endereçado a quem planeja, com:
1. a etapa e os commits (assunto), com os arquivos de cada um;
2. as premissas conferidas e o que não bateu, com `arquivo:linha`;
3. cada critério de aceite da etapa pelo número: o comando, o arquivo de saída e o número medido, ou "não medido"
   com o motivo;
4. `ruff`, `mypy`, `tsc` e os testes rodados: comando, arquivo de saída, falhas novas e falhas que já existiam;
5. os desvios da spec e as decisões técnicas tomadas, com o motivo;
6. as dúvidas, cada uma com o padrão que adotaria;
7. o que conferir primeiro na validação: os pontos de maior risco do diff.

Depois dos sete itens vai anexo o relatório do revisor, pelo roteiro de `revisor.md` (D-151).
O prompt de retorno é alegação: quem planeja confere o diff contra a lista de arquivos, roda as conferências e só
então libera a etapa seguinte ou devolve os achados. O fechamento (spec condensada, `backlog.md`, `decisoes.md`,
`CHANGELOG.md`) é de quem planeja.

### Trilhas em paralelo (D-145)
Quem planeja abre as trilhas no `backlog.md`, com a ordem de integração: cada uma é uma parte ou etapa sem arquivo
em comum com outra aberta. Quem executa pode dar cada trilha a um agente próprio ou alternar entre elas.
- Uma branch por trilha (`<feature>-e<etapa>-p<parte>`, como `f65-e3-pa`), criada da `main` local, num worktree
  ao lado do checkout (`../lm-wt/<branch>`). Nada de push.
- Integração: `git rebase main` na branch e `git merge --ff-only` na `main`, na ordem do backlog. Conflito em
  `specs/`, em `memory/` ou num arquivo de outra trilha: pare e devolva.
- No worktree, só código e conferências dos arquivos tocados: `pytest -n 2` no máximo, `ruff`, `mypy`, `tsc` e
  `cargo test` com o `CARGO_TARGET_DIR` da `main`, a pasta `ui/dist` copiada dela e a pasta `Scripts` do venv da
  `main` na frente do `PATH` (os testes da casca procuram o venv na raiz do worktree e, sem ele, usam o `python`
  do `PATH`). O Python é o do venv da `main`, com `-m` a partir da raiz do worktree; antes,
  `python -c "import listener; print(listener.__file__)"` aponta o worktree.
- Só na `main` integrada, uma de cada vez e com as outras trilhas sem rodar testes: sondas da casca, fluxos CDP,
  binário release, suíte inteira e subida de versão. Medida com tempo sob compilação paralela não vale.
- O `node_modules` do worktree, se for uma junção para o da `main` (`mklink /J`), sai com `cmd /c rmdir` antes de
  apagar qualquer coisa. Remover o worktree pede o OK do dono.
- Cada trilha devolve o próprio prompt de retorno, com a branch no item 1.

## Regras de escrita
O código é a referência do que está implementado (D-109): ao achar uma divergência, ajuste o documento ao código.
A spec vem antes do código só para o que ainda vai ser feito (CP13).
1. Dono único: cada fato mora em um arquivo; os outros citam o ID (CP, D, P, U, F) sem repetir o texto.
2. Cabeçalho de duas linhas: o que é, quando ler e o tamanho-alvo. Confira o tamanho ao fechar a sessão.
3. Enumeração vira tabela ou bullet de uma frase; justificativa em uma oração.
4. Marque a certeza: [fato] (fonte ou teste), [exp] (experiência), [chute] (a medir).
5. Estado só em `backlog.md`. Nenhum outro arquivo diz o que falta fazer ou verificar.
6. Sem narrativa de sessão: nada de "hoje", de quem implementou, de hash de commit ou de ordem de trabalho.
7. `memory/` guarda só o que não está em spec nem em código; o que foi superado é apagado.
8. Markdown puro: sem HTML e sem emoji; prosa com até 120 colunas (linha de tabela pode passar); títulos previsíveis.
9. Critério de aceite sempre com número; pergunta aberta sempre com o padrão assumido.
10. Português do Brasil correto e direto; identificadores, caminhos e chaves como estão no código.
