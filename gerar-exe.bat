@echo off
setlocal EnableExtensions
rem gerar-exe.bat: o listener-meet.exe (Tauri v2 + sidecar PyInstaller) em pasta e o zip para compartilhar (F5.8/F6, D-081).
rem A logica do build mora em scripts\build_exe.py e scripts\build_tauri.py; aqui nao entra regra nova.
rem Sem acentos de proposito: o cmd le este arquivo na pagina de codigo do console (cp850), nao em UTF-8.
rem Opcoes extras da linha de comando sao repassadas ao build_exe.py (ex.: --clean, --low-priority).
rem Recusas do build_exe.py: mudanca sem commit (o zip corresponde a um commit) e o app ou um worker aberto.

title listener-meet: gerar o .exe e o zip
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
set "CODE=0"
set "VERSION="

if not exist "%PY%" (
    echo gerar-exe: nao achei o venv em .venv\Scripts\python.exe. Crie-o como o README manda:
    echo     py -3.12 -m venv .venv
    echo     .venv\Scripts\python.exe -m pip install -r requirements\windows.txt
    echo     .venv\Scripts\python.exe -m pip install -e . --no-deps
    set "CODE=2"
    goto :fim
)

for /f "delims=" %%v in ('%PY% -c "from listener import __version__; print(__version__)"') do set "VERSION=%%v"
echo gerar-exe: listener-meet %VERSION%, em pasta e no zip ^(PyInstaller + Tauri v2 em paralelo^)

echo gerar-exe: [1/2] conferindo ferramentas de build ^(requirements\build-windows.txt^)
"%PY%" -c "from pathlib import Path; from scripts.build_tauri import build_tools_satisfied; raise SystemExit(0 if build_tools_satisfied(Path('requirements/build-windows.txt')) else 1)" >nul 2>&1
if not "%errorlevel%"=="0" (
    echo gerar-exe: instalando ferramentas de build pelo lock ^(requirements\build-windows.txt^)...
    "%PY%" -m pip install -q --disable-pip-version-check -r requirements\build-windows.txt
    set "CODE=%errorlevel%"
    if not "%CODE%"=="0" (
        echo gerar-exe: a instalacao das ferramentas de build falhou ^(codigo %CODE%^)
        goto :fim
    )
) else (
    echo gerar-exe: ferramentas de build ja instaladas no lock; pulando pip install
)

echo gerar-exe: [2/2] scripts\build_exe.py --zip %* ^(sem rede; o app precisa estar fechado^)
"%PY%" scripts\build_exe.py --zip %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" (
    echo gerar-exe: o build nao saiu ^(codigo %CODE%^): o motivo esta na linha "build_exe:" acima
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
