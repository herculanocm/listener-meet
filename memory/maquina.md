# Ambiente de desenvolvimento e armadilhas conhecidas

Quando ler: ao montar o ambiente, medir algo ou mexer em áudio, processos, modelos e interface no Windows. Tudo é
[fato] medido entre 2026-10-24 e 2026-11-08, salvo indicação. Regras desta pasta: só o que não está em spec nem em
código; fato com data ou fonte; nenhum segredo; o que for superado é apagado. Tamanho-alvo: 9 KB.

## Máquinas
- **Windows 11 (o alvo).** Corporativo, com EDR. Intel Core Ultra 5 235U (12 núcleos, 14 threads, 2 de desempenho),
  31,5 GB de RAM. GPU: só a Intel Graphics integrada e a NPU; sem NVIDIA e sem CUDA (`torch.cuda.is_available()`
  falso; onnxruntime só com `CPUExecutionProvider`). Python 3.12.10 pelo `py -3.12`; o venv do projeto fica em `.venv`,
  no checkout, instalado pelo lock. Modelos em `%LOCALAPPDATA%\listener-meet\models` (large-v3-turbo, `small`, `base`).
  Monitores mudam com o lugar (4K a 150 %, 1080p a 100 %, notebook a 150 %). O terminal padrão é o Windows Terminal.
- **Windows 11, segunda máquina (2026-11-20, F5.26 e F5.27).** Intel i7-8565U (4 núcleos, 8 threads), 16 GB, dois
  monitores de 1920 x 1080 físicos, um a 125 % (1536 x 864 lógicos). Só tinha o Python 3.15: o 3.12.10 veio do
  `pymanager install 3.12` e convive com ele (`py -3.12`). O `.venv` foi criado pelo lock em 2026-11-20. Sem modelos em
  `%LOCALAPPDATA%\listener-meet\models`, sem chaves e sem PyInstaller: 6 testes falham pelo ambiente (3 do
  `test_build_exe`, `test_keys_ui` e 2 do `test_llm_request_*`). Números medidos nela não valem para a máquina alvo.
- **Linux de desenvolvimento.** Ubuntu 24.04 nativo ou WSL, sem PortAudio, sem PyInstaller e sem sudo. Venv com
  `pip install -c requirements/windows.txt -e ".[dev,llm,docx]"`, sem o extra `[pipeline]`. A suíte inteira tem ~13
  falhas do ambiente (o build do `.exe`, o widget 1 px mais alto no offscreen, os tempos dos avisos e do cartão de
  chamada, as cores do estilo, o cabeçalho dos preços cortado, o app que sai com o sensor preso): a régua de cada
  lote é nenhuma falha nova. Para medir o Whisper ou o `--live` de verdade, use um venv à parte com
  `faster-whisper==1.2.1 soundfile scipy`, sem torch.
- **Git.** Branch `main`; o remoto `origin` é um repositório público no GitHub: tudo o que entra num commit vira
  público. O dono faz o push.

## Versões travadas (lock do Windows)
torch 2.8.0+cpu · faster-whisper 1.2.1 · ctranslate2 4.8.3 · pyannote.audio 4.0.7 · onnxruntime 1.31.0 · PySide6 6.12.0
· SQLite 3.49.1 com FTS5 · proc-tap 1.1.1 · sounddevice 0.5.6 · soundfile 0.14.0 · PyAudioWPatch 0.2.12.9 ·
pycaw 20260927 · pynput 1.8.2 · google-genai 2.33.0 · openai 3.37.0 · anthropic 2.3.0. Importar os SDKs a quente:
google.genai 0,8 s, openai 0,9 s, anthropic 4,0 s.

## Áudio no Windows
- O proc-tap captura um processo e a árvore dele a 48 kHz, 2 canais, float32. O callback passa `frames = -1` (conte
  pelos bytes, 8 por frame) e entrega ~10 ms por chamada.
- O loopback de processo pega o processo e os filhos diretos, não os netos. O Teams novo toca a chamada num WebView2
  neto do `ms-teams.exe` raiz; WhatsApp e Outlook novo também usam WebView2. Por isso a captura soma a raiz com as
  sessões de áudio mais fundas (D-055).
- O loopback WASAPI não entrega nenhum pacote em silêncio: preencha pelo timestamp, e até o fim da sessão ao parar.
- O padrão do PortAudio no Windows é o MME (44,1 kHz, sem timestamp do ADC). Abra o microfone pela host API "Windows
  WASAPI" com `WasapiSettings(auto_convert=True)` a 16 kHz mono; aí o `inputBufferAdcTime` funciona. O primeiro pacote
  do microfone pode chegar ~380 a 900 ms depois do início.
- O PortAudio lê os dispositivos só ao iniciar. Reiniciá-lo sem stream aberto leva ~61 ms; a assinatura dos
  endpoints pelo Core Audio (pycaw) leva ~19 ms.
- O `GetAllSessions()` do pycaw usa o psutil e só vê a saída padrão; a sessão expõe o `ProcessId`.

## Processos e console no Windows
- O psutil leva ~4 s para enumerar processos (o EDR intercepta o `OpenProcess`); um snapshot Toolhelp32 por ctypes,
  ~30 ms.
- ctypes em 64 bits: sem `restype`, um handle volta truncado; sempre um `WinDLL` próprio, com `restype` e `argtypes`
  em `HANDLE`.
- Um processo de console que nasce sem console para herdar abre uma janela preta do Windows Terminal; fechá-la mata o
  processo com 0xC000013A, sem log. Só o `CREATE_NO_WINDOW`, sem `DETACHED_PROCESS`, dá um console sem janela (D-056).
- O console não é UTF-8 por padrão: `sys.stdout.reconfigure(encoding="utf-8")`, feito em `__main__.py`.
- `os.replace` sobre um arquivo aberto por outro processo (o Word, por exemplo) dá WinError 5.
- Um aperto de mão TLS já ficou preso 52 min dentro da verificação de certificado do Windows (truststore), de forma
  pontual. O vigia do laço corta em 120 s (D-058).

## Modelos e bibliotecas
- O cache do Hugging Face usa symlink e falha no Windows sem o Modo de Desenvolvedor (WinError 1314): baixe com
  `local_dir` (`faster_whisper.download_model(size, output_dir=...)`, `snapshot_download(repo, local_dir=...)`) e
  carregue pelo caminho local. Vale para o pyannote.
- O torchcodec não carrega sem o FFmpeg: decodifique com o soundfile e passe ao pyannote
  `{"waveform": tensor (1, N), "sample_rate": 16000}` e, ao Whisper, numpy float32 (D-025).
- O WhisperX carrega em 18 s; o faster-whisper direto, em 3,5 s.
- O model card do pyannote community-1 é restrito: sem o token, nada vem.
- O Python 3.14 instala a captura, mas o WhisperX exige menos que 3.14 e o torch ~2.8. O PySide6 6.12 tem wheel abi3.

## Interface (Qt)
- A plataforma `offscreen` não tem as fontes do sistema (cai num "Sans Serif" cerca de duas vezes mais largo): meça
  layout só com a plataforma real. Num script no Windows, ela desenha o texto como quadradinhos: para conferir os
  quadros de um vídeo exportado, rode com `QT_QPA_PLATFORM=windows`.
- Um processo sem Qt lê um monitor com escala em pixels lógicos (1536 x 864 num 1080p a 125 %) até chamar
  `SetProcessDpiAwarenessContext(PMv2)` (`Platform.use_physical_pixels`, F5.27); o Qt faz isso sozinho no app. Uma caixa
  modal aberta no `closeEvent` trava o encerramento do teste.
- Para capturar uma tela no DPI real sem aparecer para o usuário: janela em (-10000, -10000) com
  `WA_ShowWithoutActivating` e `grab()` (`scripts/win_probe.py shots`). Com `WA_DontShowOnScreen`, o diálogo sai em
  DPR 1.
- A área de transferência só sobrevive à saída quando o app sai pelo laço de eventos.
- Um diálogo num ciclo de referências, coletado pelo GC em outra thread, derruba o processo: `deleteLater()` no
  código e `gc.collect()` nos testes. Um `QMimeData` criado pelo Python derrubava o app na saída: ele nasce no C++.
- Um widget sem dono, preso por um lambda com `self` numa conexão, derruba a saída do processo (0xC0000409): use
  método, não lambda (D-062).

## Atalhos
- `Ctrl+Shift+M` muta o Teams; `Ctrl+Shift+R` recarrega a aba nos navegadores; `Ctrl+Alt+letra` é AltGr+letra no
  teclado ABNT2. Por isso os atalhos do app são `ctrl+alt+shift+letra`.
- O `GlobalHotKeys` do pynput não engole a tecla; o `RegisterHotKey` é exclusivo e a consome.

## Ferramentas
- No Git Bash do Windows, `python3` é o atalho da Microsoft Store e trava: use `.venv/Scripts/python.exe`.
- No PowerShell 5.1, um here-string passado a um executável vira argumento: mensagem de commit por arquivo
  (`git commit -F <arquivo>`), gravado em UTF-8 sem BOM.
- Medidas de tempo comparam sempre com a base da fase, com as duas cópias na mesma pasta e `--runs 7`: o ruído do
  Teams e do EDR chega a 40 %.
- Comando longo de medição roda sem `timeout` e com `python -u`.
- **Launcher do `.venv` no Windows (`pymanager`, 2026-11-27)**: `.venv\Scripts\python.exe` atua como processo
  lançador e gera um processo filho `python.exe` com PID diferente (`12868` vs `32756`). Encerrar só o `Child` do
  lançador pode deixar o serviço filho segurando o banco: use o `pid` do handshake JSON (`terminate_pid` em
  `sidecar.rs` e `scripts/tauri_probe.py`).
- **Toolchain Web/Tauri v2 no Windows 11 (2026-11-27)**: `Node v24.21.0`, `npm 11.19.0`, `Microsoft Edge WebView2
  Runtime 158.0.4370.45` e `rustup` / `rustc` / `cargo 1.100.0` (`x86_64-pc-windows-msvc` em `%USERPROFILE%\.cargo\bin`,
  instalado sem admin). Sem workload completo de C++ no Build Tools, o compilador `cl.exe 19.12`, `link.exe`, `rc.exe` e
  bibliotecas Win32/UCRT presentes em `Visual Studio\18\Community\SDK\ScopeCppSDK\vc15` compilam Tauri v2 e `cargo test`
  passando `PATH` (`VC\bin`, `SDK\bin`), `LIB` (`VC\lib`, `SDK\lib`) e `INCLUDE` (`VC\include`, `SDK\include\{um,shared,ucrt}`)
  na sessão.
- **Overlays WebView2 / Tauri v2 (2026-11-27/28)**: `backdrop-blur-xl` e animações CSS contínuas (`.rec-dot`) elevavam a
  CPU dos overlays para ~104 % de 1 núcleo; sem blur/animação + `html.overlay-transparent` (`background: transparent !important`)
  + `.shadow(false)` + `ResizeObserver` -> `resize_overlay`, ficam em `+0,78 %` parados e `0,0 %` de delta gravando.
- **Empacotamento integrado com EDR (2026-11-28)**: `scripts/build_exe.py --zip` usa `scripts/build_tauri.py` (descobre
  `~/.cargo/bin` e `ScopeCppSDK\vc15`, e cai para `--target-dir build\exe\tauri-target` se
  `ui\src-tauri\target\release\listener-meet-ui.exe` estiver em uso), gerando `listener-meet.exe` (`9,7 MB`) +
  `listener-meet-core.exe` (`72,7 MB`) em ~19 min (`12 min` PyInstaller + `6,5 min` Tauri frio; zip `352,3 MB`). O serviço
  grava log rotativo em `<db_dir>\logs\listener.log`.
- **Armadilhas da F6.3 no Windows (2026-12-01)**: no Git Bash, o `link.exe` do coreutils engana o `msvc_env()` e o
  `cargo` falha sem `cl.exe` (passar `sdk_dir=discover_msvc_sdk()` ou rodar pelo PowerShell). As sondas do front
  (`probe.mjs`) e da fila deixam `--worker --db <Temp>\lm-probe-*` vivos (até 10 min), que seguram a pasta (EPERM) e
  sujam medidas da fila: encerrar pela linha de comando e apagar as pastas com `cmd /c rmdir /s /q` (não segue a
  junção para `ui/node_modules`). O `taskkill` sem `/F` não fecha a casca (a saída normal é "Sair" da bandeja).
  Medidas com o app aberto: critério 13 (montagem de 3.000 falas) entre 95 e 188 ms no Edge headless.
