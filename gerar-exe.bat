@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem gerar-exe.bat: prepara venv/Python/npm e gera listener-meet.exe (Tauri v2 + sidecar PyInstaller) e o zip (F5.8/F6, D-081).
rem A logica do build mora em scripts\build_exe.py e scripts\build_tauri.py; aqui entra so o bootstrap de dependencias.
rem Sem acentos de proposito: o cmd le este arquivo na pagina de codigo do console (cp850), nao em UTF-8.
rem Opcoes extras da linha de comando sao repassadas ao build_exe.py (ex.: --clean, --low-priority).
rem Recusas do build_exe.py: mudanca sem commit (o zip corresponde a um commit) e o app ou um worker aberto.

title listener-meet: gerar o .exe e o zip
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
set "CODE=0"
set "VERSION="

echo gerar-exe: [1/4] conferindo ambiente Python (.venv)
if not exist "%PY%" (
    echo gerar-exe: criando .venv com Python 3.12...
    py -3.12 -m venv .venv
    set "CODE=!errorlevel!"
    if not "!CODE!"=="0" (
        echo gerar-exe: falha ao criar .venv com "py -3.12" ^(codigo !CODE!^). Instale o Python 3.12 antes.
        goto :fim
    )
) else (
    echo gerar-exe: .venv encontrado
)

echo gerar-exe: [2/4] conferindo dependencias Python (windows.txt + pacote + build-windows.txt)
"%PY%" -c "from pathlib import Path; from scripts.build_tauri import build_tools_satisfied; raise SystemExit(0 if build_tools_satisfied(Path('requirements/windows.txt'), check_pkg='listener-meet') else 1)" >nul 2>&1
if not "!errorlevel!"=="0" (
    echo gerar-exe: instalando dependencias Python pelo lock ^(requirements\windows.txt^)...
    "%PY%" -m pip install --disable-pip-version-check -r requirements\windows.txt
    set "CODE=!errorlevel!"
    if not "!CODE!"=="0" (
        echo gerar-exe: a instalacao de requirements\windows.txt falhou ^(codigo !CODE!^)
        goto :fim
    )
    echo gerar-exe: instalando pacote listener-meet em modo editavel...
    "%PY%" -m pip install --disable-pip-version-check -e . --no-deps
    set "CODE=!errorlevel!"
    if not "!CODE!"=="0" (
        echo gerar-exe: a instalacao do pacote listener-meet falhou ^(codigo !CODE!^)
        goto :fim
    )
) else (
    echo gerar-exe: dependencias Python ja instaladas no lock; pulando pip install
)

"%PY%" -c "from pathlib import Path; from scripts.build_tauri import build_tools_satisfied; raise SystemExit(0 if build_tools_satisfied(Path('requirements/build-windows.txt')) else 1)" >nul 2>&1
if not "!errorlevel!"=="0" (
    echo gerar-exe: instalando ferramentas de build pelo lock ^(requirements\build-windows.txt^)...
    "%PY%" -m pip install -q --disable-pip-version-check -r requirements\build-windows.txt
    set "CODE=!errorlevel!"
    if not "!CODE!"=="0" (
        echo gerar-exe: a instalacao das ferramentas de build falhou ^(codigo !CODE!^)
        goto :fim
    )
) else (
    echo gerar-exe: ferramentas de build ja instaladas no lock; pulando pip install
)

echo gerar-exe: [3/4] conferindo dependencias do front (ui\node_modules)
"%PY%" -c "from pathlib import Path; from scripts.build_tauri import ui_deps_satisfied; raise SystemExit(0 if ui_deps_satisfied(Path('ui')) else 1)" >nul 2>&1
if not "!errorlevel!"=="0" (
    where npm >nul 2>&1
    if not "!errorlevel!"=="0" (
        echo gerar-exe: npm nao encontrado no PATH. Instale o Node.js antes.
        set "CODE=2"
        goto :fim
    )
    echo gerar-exe: instalando dependencias do front ^(npm ci em ui\^)...
    pushd ui
    call npm ci
    set "CODE=!errorlevel!"
    popd
    if not "!CODE!"=="0" (
        echo gerar-exe: a instalacao das dependencias do front ^(npm ci^) falhou ^(codigo !CODE!^)
        goto :fim
    )
) else (
    echo gerar-exe: dependencias do front ^(ui\node_modules^) ja instaladas; pulando npm ci
)

for /f "delims=" %%v in ('%PY% -c "from listener import __version__; print(__version__)"') do set "VERSION=%%v"
echo gerar-exe: [4/4] listener-meet %VERSION% - scripts\build_exe.py --zip %* ^(PyInstaller + Tauri v2 em paralelo; o app precisa estar fechado^)
"%PY%" scripts\build_exe.py --zip %*
set "CODE=!errorlevel!"
if not "!CODE!"=="0" (
    echo gerar-exe: o build nao saiu ^(codigo !CODE!^): o motivo esta na linha "build_exe:" acima
    goto :fim
)
echo.
echo gerar-exe: pronto
echo     o app: build\exe\dist\listener-meet\listener-meet.exe
echo     o zip: build\exe\listener-meet-%VERSION%-win64.zip  ^(compartilhe o zip inteiro: o .exe sozinho nao roda^)

:fim
rem a pausa segura a janela com o resultado (dois cliques, PowerShell); com a entrada redirecionada, ela nao espera
pause
exit /b %CODE%
