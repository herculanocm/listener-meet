@echo off
setlocal EnableExtensions EnableDelayedExpansion
rem gerar-exe.bat: preflight, bootstrap de dependencias e build integrado (Tauri v2 + sidecar PyInstaller) (F6.16, D-081).
rem Sem acentos de proposito: o cmd le este arquivo na pagina de codigo do console (cp850), nao em UTF-8.
rem Opcoes: --no-zip (pula o .zip, inclusive com mudancas locais sem commit); demais flags vao para scripts\build_exe.py.

title listener-meet: gerar o .exe e o zip
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
set "CODE=0"
set "USE_ZIP=1"
set "USER_NO_ZIP=0"
set "EXTRA_ARGS="
set "NEED_PY=1"
set "NEED_UI=1"
set "HAS_UV=0"
set "VERSION="

:parse_args
if "%~1"=="" goto :args_done
if /i "%~1"=="--no-zip" (
    set "USER_NO_ZIP=1"
    set "USE_ZIP=0"
) else (
    set "EXTRA_ARGS=!EXTRA_ARGS! %1"
)
shift
goto :parse_args
:args_done

set "BOOT_CMD="
if exist "%PY%" (
    set BOOT_CMD="%PY%"
) else (
    py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if "!errorlevel!"=="0" (
        set BOOT_CMD=py -3.12
    ) else (
        python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
        if "!errorlevel!"=="0" set BOOT_CMD=python
    )
)
if not defined BOOT_CMD (
    echo gerar-exe: Python 3.12+ nao encontrado ^(tente: winget install Python.Python.3.12^).
    set "CODE=2"
    goto :fim
)

echo gerar-exe: [1/4] conferindo ambiente e pre-requisitos
set "PRE_FLAGS=--preflight"
if "!USER_NO_ZIP!"=="1" set "PRE_FLAGS=--preflight --no-zip"
!BOOT_CMD! scripts\build_env.py !PRE_FLAGS!
set "CODE=!errorlevel!"
if "!CODE!"=="10" (
    set "USE_ZIP=0"
    set "CODE=0"
)
if not "!CODE!"=="0" (
    echo gerar-exe: preflight bloqueou o build ^(codigo !CODE!^). Corrija acima e rode novamente.
    goto :fim
)

echo gerar-exe: [2/4] conferindo ambiente Python ^(.venv^) e dependencias
if not exist "%PY%" (
    echo gerar-exe: criando .venv com Python 3.12...
    !BOOT_CMD! -m venv .venv
    set "CODE=!errorlevel!"
    if not "!CODE!"=="0" (
        echo gerar-exe: falha ao criar .venv ^(codigo !CODE!^).
        goto :fim
    )
) else (
    echo gerar-exe: .venv encontrado
)

for /f "tokens=1,2 delims==" %%k in ('"%PY%" scripts\build_env.py --check-deps') do set "%%k=%%l"
if "!NEED_PY!"=="1" (
    if "!HAS_UV!"=="1" (
        echo gerar-exe: instalando locks Python com uv ^(windows.txt + build-windows.txt^)...
        uv pip install --python "%PY%" -r requirements\windows.txt -r requirements\build-windows.txt
        set "CODE=!errorlevel!"
        if not "!CODE!"=="0" (
            echo gerar-exe: uv pip install falhou ^(codigo !CODE!^)
            goto :fim
        )
        uv pip install --python "%PY%" --no-deps --no-build-isolation -e .
        set "CODE=!errorlevel!"
    ) else (
        echo gerar-exe: instalando locks Python com pip --prefer-binary ^(windows.txt + build-windows.txt^)...
        "%PY%" -m pip install --prefer-binary --disable-pip-version-check -r requirements\windows.txt -r requirements\build-windows.txt
        set "CODE=!errorlevel!"
        if not "!CODE!"=="0" (
            echo gerar-exe: pip install dos locks falhou ^(codigo !CODE!^)
            goto :fim
        )
        "%PY%" -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
        set "CODE=!errorlevel!"
    )
    if not "!CODE!"=="0" (
        echo gerar-exe: falha ao instalar o pacote listener-meet ^(codigo !CODE!^)
        goto :fim
    )
) else (
    echo gerar-exe: dependencias Python ja instaladas no lock; pulando instalacao
)

echo gerar-exe: [3/4] conferindo dependencias do front ^(ui\node_modules^)
if "!NEED_UI!"=="1" (
    echo gerar-exe: instalando dependencias do front ^(npm ci --prefer-offline em ui\^)...
    pushd ui || (set "CODE=1" & goto :fim)
    call npm ci --no-audit --no-fund --prefer-offline
    set "CODE=!errorlevel!"
    popd
    if not "!CODE!"=="0" (
        echo gerar-exe: npm ci falhou ^(codigo !CODE!^)
        goto :fim
    )
) else (
    echo gerar-exe: dependencias do front ^(ui\node_modules^) ja instaladas; pulando npm ci
)

set "BUILD_FLAGS="
if "!USE_ZIP!"=="1" set "BUILD_FLAGS=--zip"
echo gerar-exe: [4/4] listener-meet !VERSION! - scripts\build_exe.py !BUILD_FLAGS!!EXTRA_ARGS! ^(PyInstaller + Tauri v2 em paralelo; logs em build\exe\logs\^)
"%PY%" scripts\build_exe.py !BUILD_FLAGS!!EXTRA_ARGS!
set "CODE=!errorlevel!"
if not "!CODE!"=="0" (
    echo gerar-exe: o build nao saiu ^(codigo !CODE!^). Veja o motivo acima ou em build\exe\logs\.
    goto :fim
)
echo.
echo gerar-exe: pronto
echo     o app: build\exe\dist\listener-meet\listener-meet.exe
if "!USE_ZIP!"=="1" (
    echo     o zip: build\exe\listener-meet-!VERSION!-win64.zip  ^(compartilhe o zip inteiro: o .exe sozinho nao roda^)
) else (
    echo     sem zip ^(--no-zip ou copia sem-git^): rode pelo listener-meet.exe na pasta acima
)

:fim
rem a pausa segura a janela com o resultado (dois cliques, PowerShell); com a entrada redirecionada, ela nao espera
pause
exit /b %CODE%
