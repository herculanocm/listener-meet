# Roadmap — o que vem pela frente

Quando ler: ao planejar a próxima entrega. O que já foi entregue está no `CHANGELOG.md`, e o contrato de cada feature,
em `features/`. O estado de cada item está no `backlog.md`. Esforço em dias de foco é [chute]. Tamanho-alvo: 3 KB.

## Entregue
F1 a F5.21 e F5.25 a F5.27 estão implementadas (versão 0.16.0). Até a F5.15, os gates foram dados por cumpridos pelo uso
real do app no Windows, sem os números (D-090). Da F5.16 em diante, o aceite de cada spec é conferido no uso, e o que
falta está em "Verificar no Windows", no backlog.

## Próximas entregas
| Fase | Entrega | Gate, medido em uso real | Esforço |
| --- | --- | --- | --- |
| F5.28 Correções, fluidez e performance | revisão e fila rápidas, `text_llm` na ata/chat, cache e paralelismo na LLM, marcador fora da captura, bandeja enxuta (`U-185` a `U-187`), exportação rápida, suíte paralela | critérios da F5.28 medidos no Windows e na suíte (`--tudo` sem falhas novas) | 2 a 3 d |
| F6 Telas completas | janela principal (Gravar, Histórico, Perfis com "Você", Config. e Fila viva); `WarmupPane` 150 % DPI + diálogo leve em chamada; revisão na reunião; player c/ barra e 1x-2x; `Ctrl+F`; CP8; backup; tema à mão | G6: uma semana de uso diário sem terminal; todo CP8 editável em uso | 7 a 10 d |
| F6.1 Copiloto c/ memória contínua | Micro-RAG local nas sugestões, dossiê vivo, `screen_summary` na ata, briefing no `WarmupPane`, reconciliação de ações abertas e exemplos de busca semântica no agente | precedentes locais em até 20 ms; zero ação duplicada em 3 reuniões seguidas | 4 a 5 d |
| F6.2 Aprendizado e 2ª opinião | glossário e estilo do diff `text_llm -> text_edited`, ações descartadas e títulos; `llm.audio_second_opinion` em clusters pendentes (CP11); acerto de `decision_source` no `--check` | termos editados promovidos e 2ª opinião validada com áudio | 3 a 4 d |
| F7 Linux e macOS | adaptadores em `listener/platform/linux/` e `macos/` e empacotamento por sistema (CP15) | G7: testes de plataforma simulada nos 3 sistemas; 1 reunião real cada | sem estimativa |

## Ideias avaliadas, sem spec
- Refazer a sugestão das vozes pendentes também nas reuniões antigas quando uma pessoa ganha uma referência nova, e
  apontar a referência de voz que parece confirmação errada, sem apagar nada. Só se o uso mostrar gente conhecida
  caindo em pendente ou com o nome errado.
- Tradução da interface: os textos são fixos em pt-BR; prever `tr()` do Qt ou gettext antes da F6 (CP15).
- Correção da deriva de relógio entre os canais: hoje só é medida; vira spec se uma reunião mostrar mais de 100 ms por
  hora no `--check` (P22).
