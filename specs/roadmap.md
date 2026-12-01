# Roadmap — o que vem pela frente

Quando ler: ao planejar a próxima entrega. O que já foi entregue está no `CHANGELOG.md`, e o contrato de cada feature,
em `features/`. O estado de cada item está no `backlog.md`. Esforço em dias de foco é [chute]. Tamanho-alvo: 3 KB.

## Entregue
F1 a F5.21, F5.25 a F5.28, F6 e F6.1 a F6.3 estão implementadas (versão 0.22.1). Até a F5.15, os gates foram dados por
cumpridos pelo uso real do app no Windows, sem os números (D-090). Da F5.16 em diante, o aceite de cada spec é
conferido no uso, e o que falta está em "Verificar no Windows", no backlog.

## Próximas entregas
| Fase | Entrega | Gate, medido em uso real | Esforço |
| --- | --- | --- | --- |
| F6.4 Acabamento para o G6 | prazo do cliente só para leitura, tela de conexão, legenda do Pré-voo, sondas medindo no Windows, regressão da casca, testes instáveis | critérios da spec; pacote 0.22.2 | 2 a 3 d |
| F6.5 Queda e retomada do serviço | a partida recupera a gravação interrompida, a casca vigia e relança o serviço, o Workspace religa, a parada espera salvar | matar o serviço gravando: reunião na fila e Workspace religado em até 10 s | 3 a 4 d |
| F6.6 Aparelhos no serviço | vida dos canais no laço do serviço, thread dos aparelhos, aviso na ilha, listas vivas na gravação | desplugar e replugar o fone sem buraco acima de 1 s | 3 a 5 d |
| G6 e remoção do PySide6 | uma semana de uso diário do pacote sem terminal; depois, sai `listener/ui/` e o PySide6 (`features/F6-playbook-windows.md`) | G6 e o OK do dono | 3 a 4 d |
| F6.7 Workspace confiável | erro que aparece, edição que chega às outras janelas, rascunho que fica, modo estreito, teclado nos modais, transcrição longa | critérios da spec, 0 ação que falha calada | 4 a 5 d |
| F7 Linux e macOS | adaptadores em `listener/platform/linux/` e `macos/` e empacotamento por sistema (CP15) | G7: testes de plataforma simulada nos 3 sistemas; 1 reunião real cada | sem estimativa |

## Ideias avaliadas, sem spec
- Saúde da captura: a morte da thread de trabalho marcar a reunião e avisar na ilha (hoje é dívida).
- Batida de coração entre a casca e o serviço, para o serviço que trava sem sair. Só se o G6 mostrar o caso.
- Refazer a sugestão das vozes pendentes também nas reuniões antigas quando uma pessoa ganha uma referência nova, e
  apontar a referência de voz que parece confirmação errada, sem apagar nada. Só se o uso mostrar gente conhecida
  caindo em pendente ou com o nome errado.
- Tradução da interface: os textos são fixos em pt-BR; no Workspace, um dicionário próprio, sem dependência (CP15).
- Correção da deriva de relógio entre os canais: hoje só é medida; vira spec se uma reunião mostrar mais de 100 ms por
  hora no `--check` (P22).
