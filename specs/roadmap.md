# Roadmap do Listener Meet

Quando ler: ao planejar uma entrega. Tamanho-alvo: 4 KB. Estado em [backlog.md](backlog.md).
Histórico em [CHANGELOG.md](../CHANGELOG.md), incluindo a migração para React e Tauri e a retirada do ao vivo.

## Entregas aprovadas para Windows (D-174)

| Spec | Entrega | Resultado esperado |
| --- | --- | --- |
| [F6.20](features/F6.20-confianca-na-gravacao.md) | Confiança na gravação, no Pré-voo e no envio de telas | Garantir que a fonte, as pessoas, o mudo e o envio de imagens correspondam à escolha do usuário. |
| [F6.30](features/F6.30-titulo-horario-teams.md) | Título do Teams | Vincular o horário agendado à gravação no Pré-voo. |
| [F6.21](features/F6.21-revisoes-da-ata.md) | Correções humanas na memória da reunião | Fazer uma decisão corrigida valer no próximo resumo, no briefing e nas buscas. |
| [F6.22](features/F6.22-backup-verificavel.md) | Backup verificável | Criar uma cópia recuperável e conferir reuniões sem substituir a base ativa. |
| [F6.23](features/F6.23-memoria-de-projetos.md) | Memória evolutiva de projetos | Entender o que mudou desde a reunião anterior, com acesso às falas. |
| [F6.24](features/F6.24-contradicoes.md) | Mudanças e contradições entre decisões | Conferir se uma decisão anterior foi alterada e localizar as duas evidências. |
| [F6.25](features/F6.25-radar-de-compromissos.md) | Radar de compromissos | Separar o que devo fazer do que espero dos outros e identificar pendências repetidas. |
| [F6.26](features/F6.26-cobertura-da-busca.md) | Cobertura por pergunta | Saber quais reuniões estavam acessíveis no recorte de uma resposta. |
| [F6.27](features/F6.27-revisao-da-ata.md) | Revisão inteligente da ata | Revisar os pontos com incerteza antes de compartilhar uma ata. |
| [F6.28](features/F6.28-produtividade.md) | Painel pessoal de produtividade e qualidade | Consultar tempo, pendências, custo e correções por série, período e modelo. |
| [F6.29](features/F6.29-previa-de-envio.md) | Prévia do envio à IA | Conferir e excluir quadros e verificar modalidade, modelo e estimativa antes do envio. |

Os critérios mensuráveis estão no Aceite de cada spec. Corrigir primeiro envio de imagens, mudo, captura e convidados.
Priorizar em seguida a consistência das revisões e a recuperação dos dados. Aplicar a divisão gradual de módulos
grandes ao tocar a área. Para o pacote do Windows, seguir o [roteiro](features/F6-playbook-windows.md) com OK do dono.

## Futuro

- [F7](features/F7-linux-macos.md) adiada por decisão do dono. Sem desenvolvimento para Linux ou macOS nesta frente.
- Monitorar travamento do serviço sem queda se o uso real mostrar o caso.
- Avaliar tradução da interface e correção de deriva se passar de 100 ms por hora no diagnóstico (P22).
