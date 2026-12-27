# Roadmap do Listener Meet

Quando ler: ao planejar uma entrega. Tamanho-alvo: 4 KB. Estado em [backlog.md](backlog.md).
Histórico em [CHANGELOG.md](../CHANGELOG.md), incluindo a migração para React e Tauri e a retirada do ao vivo.

## Validação no Windows

Conferir no Windows 11 os fluxos aprovados em D-174, incluindo a prévia da F6.29 na casca Tauri.
Os critérios estão no Aceite de cada spec e as verificações pendentes no [backlog](backlog.md).
Aplicar a divisão gradual de módulos grandes ao tocar a área. Para o pacote do Windows, seguir o [roteiro](features/F6-playbook-windows.md) com OK do dono.

## Futuro

- [F7](features/F7-linux-macos.md) adiada por decisão do dono. Sem desenvolvimento para Linux ou macOS nesta frente.
- Monitorar travamento do serviço sem queda se o uso real mostrar o caso.
- Avaliar tradução da interface e correção de deriva se passar de 100 ms por hora no diagnóstico (P22).
