# F6 — Telas completas, Workspace moderno e casca Tauri v2

Status: implementada · Base PySide6: 0.18.0 (2026-11-22; D-120, D-121, mantida na transição) · Redesign Workspace + Tauri v2: 0.21.0 (2026-11-27; D-126, validação no Windows 11 pendente em [F6-playbook-windows.md](F6-playbook-windows.md))
CPs: CP3, CP5, CP6, CP7, CP8, CP9, CP10, CP11, CP12, CP13, CP14, CP15, CP17
Quando ler: ao trabalhar no serviço local (`listener/service/`), na nova interface Web (`ui/`), na casca Tauri v2 (`ui/src-tauri/`) ou na base PySide6 mantida durante a transição (`MainWindow`, perfis, configurações, player, manutenção do banco). Tamanho-alvo: 10 KB.

## Objetivo
O usuário opera o `listener-meet` inteiro em uma interface moderna, fluida e adaptável (Workspace único + Ilha de gravação
unificada + cartões discretos), sem terminal, com gestão completa de perfis de voz, configurações totais (CP8) e core
100 % em Python via serviço local.

## Escopo
1. **Serviço local Python (`listener/service/`)**: servidor HTTP JSON + Server-Sent Events (SSE) em `127.0.0.1` (porta
   efêmera ou configurada), autenticado por token aleatório por sessão (`Bearer`), construído sobre a biblioteca padrão
   do Python 3.12 (zero dependência nova no Python) e sem importar Qt nem `torch`. Expõe o core completo: onboarding,
   pré-voo/dispositivos/presets, controle de gravação + eventos em tempo real, reuniões (ata, resumos, ações,
   transcrição, linha do tempo, marcadores, sugestões, chat, exportação, stream de áudio/waveform), revisão de falantes
   inline, busca híbrida, ações abertas, perguntar à base, pessoas/perfis/vozes desconhecidas (`U-007`), fila/custos,
   armazenamento/backup (`U-010`) e configurações totais (CP8 + provedores + prompts). Entrada CLI: `python -m listener --service`.
2. **Workspace principal moderno (`ui/`, React + TypeScript + Tailwind CSS + Vite)**:
   - Janela única adaptável (640 px até 4K a 150 %) com sidebar colapsável, rodapé de atividade e Command Palette (`Ctrl+K`, `U-197`).
   - **Pré-voo ("Antes de gravar")**: seleção de microfone com medidor e teste de 3 s, cards de apps tocando com medidores
     e selo de reunião, prévia dos monitores para gravação de tela, presets em pills, idioma, sala, ao vivo, sugestões,
     objetivo e glossário.
   - **Reuniões (Lista + Split View, `U-198`)**: busca instantânea com filtros em chips; reunião aberta em dois painéis
     redimensionáveis (Resumo/Ata/Ações + Linha do Tempo interativa + Sugestões à esquerda; Transcrição sincronizada +
     Chat da reunião + Marcadores à direita), revisão de falantes inline com atalhos de teclado (`U-199`), player dock fixo
     com scrubber e velocidade `1× / 1,25× / 1,5× / 2×` (`U-200`) e opção de abrir em nova janela.
   - **Ações abertas**: visão consolidada agrupada por urgência/dono, marcação em 1 clique e salto à evidência.
   - **Perguntar à base**: chat local em duas colunas, sugestões no estado vazio, citações `[mm:ss]` clicáveis e tabela
     "Ver dados" inline.
   - **Pessoas & Vozes (`U-202`, `U-007`)**: fichas editáveis, amostras de áudio inline, criação/exclusão/mesclagem de perfis
     e caixa de "vozes desconhecidas" agrupadas por similaridade.
   - **Atividade & Custos**: fila em tempo real (pausar, retomar, cancelar, tentar de novo, reprocessar) e custos da LLM
     por mês e por provedor.
   - **Configurações totais (CP8, `U-201`, `U-205`)**: busca nas configurações, switches, capturador visual de atalhos, tema
     escolhido à mão (`system`, `light`, `dark`; `U-014`), chaves/provedores com teste, editor de prompts com restaurar
     padrão, tamanho do banco com projeção + backup com progresso (`U-010`) e Sobre/Apoiar.
   - **Onboarding**: fluxo guiado de primeiro uso dentro da janela principal quando ainda não há perfil "Você".
3. **Ilha de gravação + Drawer ao vivo unificado (`/#/overlay/island`, `/#/overlay/drawer`, `U-203`, `U-204`)** e **cartões
   de sistema (`/#/overlay/toast`, `/#/overlay/call-prompt`)**:
   - Ilha flutuante compacta (relógio tabular, medidores L/R, saúde, pausar, marcador inline, mudo, dispositivos, tela,
     sugerir, parar e descartar afastado).
   - Drawer acoplado unificando Legendas em chat, Sugestões ao vivo e Resumo parcial (aposenta a `LiveWindow` separada),
     com modo recolhido de 1 linha.
4. **Casca nativa Tauri v2 (`ui/src-tauri/`) e sonda Windows 11 (`scripts/tauri_probe.py`)**:
   - Gerencia o sidecar `listener --service`, aplica Mica no Windows 11, bandeja nativa, instância única e overlays com
     `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` e `WS_EX_NOACTIVATE`.
   - Sonda de go/no-go para o Windows 11 medir CPU/RAM, foco e exclusão de captura no Teams antes de aposentar o PySide6.

## Base PySide6 (0.18.0, D-120, D-121 — mantida durante a transição)
1. **Janela principal unificada (`MainWindow`, `U-191`)**: `listener/ui/main_window.py`, `main_host.py`,
   `queue_indicator.py` (barra lateral Fluent com `Gravar`, `Histórico`, `Perfis`, `Configurações` e indicador vivo da
   fila); `WarmupPane` (`warmup_pane.py`) rolável a 150 % DPI; `WarmupDialog` (`warmup.py`) não-modal fora da captura;
   `SummaryDialog` sem bloqueio modal.
2. **Perfis de voz completos (`ProfilesPage`, `EMBED_RANGE`, `U-007`)**: `listener/pipeline/profile_ops.py` (`merge_people`,
   `split_profile`, `suggest_split_groups`, `delete_person` mantendo ou apagando nomes em v12), `embed_range.py`,
   `unknown_voices.py` + `unknown_voices_view.py` e `profiles_page.py` + `profiles_actions.py`.
3. **Reunião unificada, player avançado e busca local (`U-188`, `U-189`, `U-190`)**: `VoicesPane` (`voices_pane.py`) como
   aba `"Vozes"` na `MeetingWindow` (`ReviewDialog` fachada), `player_speed.py` (WSOLA em `numpy`, `1x`–`2x`) com scrubber
   clicável e `find_bar.py` (`Ctrl+F`).
4. **Configurações totais (`CP8`), tema manual (`U-014`), manutenção do banco (`U-010`) e assistente (`U-013`)**:
   `SettingsPane` (`settings_min.py`), captura de atalhos (`settings_hotkeys.py`), presets editáveis (`settings_presets.py`),
   `ui.theme` em tempo real, `listener/store/maintenance.py` (`project_storage`, `backup_db`, `move_db`),
   `bootstrap.write_db_dir` atômico e `wizard_app.py`. Suíte da entrega `0.18.0` fechada com 2.140 testes verdes, `ruff` e
   `mypy` (Windows/Linux) limpos e 9 correções da revisão independente (`D-121`).

## Fora de escopo
- Remover `listener/ui/` (PySide6) antes de a sonda e o uso real no Windows 11 fecharem o aceite (os testes existentes
  seguem verdes).
- Mudar o esquema do SQLite (v12 continua intacto) ou a arquitetura dos workers (`--worker`, `--live`, `--screen`).
- Empacotamento Linux/macOS (F7).

## Cláusulas
- **CP5**: tela Pessoas & Vozes expõe perfis do pyannote, amostras, mesclagem e caixa de vozes desconhecidas.
- **CP6**: Pré-voo completo acessível por `+ Nova gravação`, bandeja e atalho global.
- **CP7**: interface corporativa moderna em Tauri v2 + React/Tailwind sobre o core Python (`D-126`), mantendo PySide6 na transição.
- **CP8**: toda chave de `SPECS` editável com busca, escopo visível (`aplica agora` / `próxima gravação`) e restaurar padrão.
- **CP9 / CP10**: tudo continua no SQLite local, incluindo `ui.theme` e `ui.playback_rate`; chaves permanecem no banco.
- **CP12**: todas as melhorias `U-188` a `U-191` (PySide6) e `U-196` a `U-205` (Workspace + Tauri v2) saem prontas de fábrica.
- **CP13**: aprovada pelo dono em 2026-11-22 (`D-120`) e 2026-11-27 (`D-126`).
- **CP14 / CP15**: 100 % CPU e open source; nada de Win32 fora de `listener/platform/win32/` e `ui/src-tauri/src/win32.rs`.
- **CP17**: serviço Python 3.12+ usando stdlib moderna, `slots`, PEP 695 e zero dependência nova.

## Interface
- `U-007`, `U-010`, `U-013`, `U-014`, `U-188` a `U-191` (PySide6) e `U-196` a `U-205` (aprovadas em `D-126`).
- Tema Claro, Escuro e Sistema (`ui.theme`), contrastes WCAG ≥ 4,5:1, movimento reduzido respeitado (`prefers-reduced-motion`).
- Atalhos: `Ctrl+K` (Command Palette), `Ctrl+F` (busca), `Espaço` / `←` / `→` (player), atalhos da revisão inline
  (`Enter`, `Espaço`, `↑/↓`, `L`, `O`, `N`, `M`, `I`, `E`).

## Dados
- Sem migração de esquema (mantém v12).
- Novas chaves em `listener/config/defaults.py` (`SPECS`):
  - `ui.theme` (`"system"`, escolhas `frozenset(THEME_MODES)` = `{"system", "light", "dark"}`, escopo `NOW`, F6).
  - `ui.playback_rate` (`1.0`, float `0.5..3.0`, escopo `NOW`, F6).

## Comportamento
- O serviço Python liga em `127.0.0.1:0` (ou `--port`), gera token efêmero de 32 bytes e imprime JSON de handshake no
  stdout (`{"url": "...", "token": "...", "pid": ...}`) para a casca Tauri (ou abre o navegador com `--open-browser`).
- Toda requisição à `/api/*` exige `Authorization: Bearer <token>` (ou `?token=...` apenas para `EventSource` e `<audio>`).
- Em erro de banco ocupado ou rede ausente, respostas JSON estruturadas (`{"error": "..."}`) com status HTTP adequado;
  nunca vaza chave, fala ou caminho pessoal no log (`D-053`).
- A parada do serviço encerra streams SSE, gravação ativa (se houver, salvando com segurança) e fecha o `Store`.

## Aceite
1. Suíte Python do serviço (`tests/test_service_*.py`) cobrindo auth, reuniões, revisão inline, busca, ações, pessoas/vozes
   desconhecidas, fila, configurações, armazenamento/backup e eventos SSE: 100 % verde, `ruff` e `mypy` limpos.
2. Build de produção do frontend (`cd ui && npm run build` e `npx tsc --noEmit`) sem erros nem warnings de tipo.
3. No Windows 11 (sonda `scripts/tauri_probe.py` e uso real, seguindo `F6-playbook-windows.md`):
   - Abertura do Workspace a frio ≤ 2,0 s; RAM parada ≤ 220 MB.
   - Overlays (`island`, `drawer`, `toast`) excluídos da captura no Teams (`WDA_EXCLUDEFROMCAPTURE`) e sem roubar foco (`WS_EX_NOACTIVATE`).
   - CPU adicional dos overlays durante gravação com `--live` + `--screen` ≤ 3 % de um núcleo (caso contrário, manter modo híbrido).
   - G6: uma semana de uso diário sem terminal; toda configuração do CP8 editável em uso.

## Riscos
- **WebView2 em múltiplas janelas flutuantes consumir CPU/RAM demais durante gravação**: mitigado pela sonda Lote 0
  (`scripts/tauri_probe.py`) e manutenção do PySide6 até a confirmação no Windows 11.
- **EDR/SmartScreen em dois executáveis**: mitigado por named/loopback estritamente em `127.0.0.1` sem escutar rede
  externa e validação na máquina corporativa antes de gerar o `.exe` final.
- **Segurança do serviço local**: token efêmero obrigatório em todas as rotas `/api/*` e bloqueio de `Origin` externo.
