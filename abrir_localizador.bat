@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "APPDIR=%~dp0"
set "VENV=%APPDIR%venv_localizador"
set "MARCA=%VENV%\.componentes_ok"
set "LOG=%APPDIR%instalacao_log.txt"
set "BASEPY="
set "FALTA="
set "MODO=normal"

if /i "%~1"=="/console" set "MODO=console"
if /i "%~1"=="/reparar" if exist "%MARCA%" del /q "%MARCA%"
if /i "%~1"=="/refazer" if exist "%VENV%" rmdir /s /q "%VENV%"

if not exist "%APPDIR%localizador_placas.py" goto :semprograma

rem ---------- ja preparado: abre direto, sem instalar nada
if exist "%MARCA%" if exist "%VENV%\Scripts\pythonw.exe" goto :abrir

title Localizador de Placas - preparacao na primeira vez
echo ============================================================
echo   Localizador de Placas - preparacao (so na primeira vez)
echo ============================================================
echo.
echo Vou preparar o ambiente do programa com o Python 3.12 e instalar
echo os componentes. Isto so acontece agora: nas proximas vezes este
echo arquivo abre o programa direto, sem instalar nada.
echo Pode demorar alguns minutos e precisa de internet.
echo Se algo der errado depois, rode: abrir_localizador.bat /reparar
echo.

rem ---------- 1) Python 3.12
call :acharpython
if defined BASEPY goto :temPython
echo Python 3.12 nao encontrado neste computador.
call :instalarpython
call :acharpython
if defined BASEPY goto :temPython
goto :semPython

:temPython
echo Python escolhido: %BASEPY%
"%BASEPY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 goto :semTk

rem ---------- 2) ambiente isolado do programa
if exist "%VENV%\Scripts\python.exe" goto :venvOk
echo.
echo Criando o ambiente isolado do programa...
"%BASEPY%" -m venv "%VENV%"
if errorlevel 1 goto :falhaVenv
:venvOk
set "PY=%VENV%\Scripts\python.exe"

rem ---------- 3) pacotes
echo.
echo [1/5] Atualizando o pip...
"%PY%" -m pip install --upgrade pip setuptools wheel
if errorlevel 1 goto :falhaPip

echo.
echo [2/5] Instalando os componentes. Pode demorar varios minutos...
"%PY%" -m pip install --upgrade pillow numpy opencv-python rapidocr onnxruntime pyautogui "fast-alpr[onnx]"
if not errorlevel 1 goto :pipOk
echo.
echo [AVISO] A instalacao em conjunto falhou. Tentando um pacote por vez...
for %%K in (pillow numpy opencv-python onnxruntime rapidocr pyautogui "fast-alpr[onnx]") do call :umpacote "%%~K"
:pipOk

echo.
echo [3/5] Ajustando o OpenCV para ficar uma unica versao...
"%PY%" -m pip uninstall -y opencv-python opencv-python-headless opencv-contrib-python >nul 2>&1
"%PY%" -m pip install --upgrade --no-deps opencv-python

rem ---------- 4) conferencia
echo.
echo [4/5] Verificando os componentes...
"%PY%" --version
for %%M in (tkinter PIL numpy cv2 onnxruntime pyautogui fast_alpr) do call :testarmodulo %%M
set "OCR="
"%PY%" -c "import rapidocr_onnxruntime" >nul 2>&1 && set "OCR=rapidocr_onnxruntime"
if not defined OCR "%PY%" -c "import rapidocr" >nul 2>&1 && set "OCR=rapidocr"
if defined OCR echo   [OK]     OCR: %OCR%
if not defined OCR echo   [FALHOU] OCR - rapidocr
if not defined OCR set "FALTA=1"

rem ---------- 5) modelos de OCR e do leitor de placas
echo.
echo [5/5] Preparando o OCR e o leitor de placas. Na primeira vez baixa os modelos...
"%PY%" "%APPDIR%localizador_placas.py" --baixar-modelos
if errorlevel 1 set "FALTA=1"

"%PY%" --version > "%LOG%" 2>&1
"%PY%" -m pip list >> "%LOG%" 2>&1

if defined FALTA goto :avisoFinal
echo 2026.11> "%MARCA%"
echo.
echo ============================================================
echo   PRONTO. Abrindo o programa...
echo   Das proximas vezes ele abre direto, sem instalar nada.
echo ============================================================
timeout /t 3 /nobreak >nul
goto :abrir

:abrir
if /i "%MODO%"=="console" goto :console
start "" "%VENV%\Scripts\pythonw.exe" "%APPDIR%localizador_placas.py"
endlocal
exit /b 0

:console
"%VENV%\Scripts\python.exe" "%APPDIR%localizador_placas.py"
echo.
pause
endlocal
exit /b 0

:avisoFinal
echo.
echo ============================================================
echo   TERMINOU COM PENDENCIAS: veja os itens FALHOU acima.
echo ============================================================
echo   - Confira a internet ou o proxy e rode este arquivo de novo.
echo   - Para tentar de novo: abrir_localizador.bat /reparar
echo   - Para recriar tudo do zero: abrir_localizador.bat /refazer
echo   - A lista de pacotes instalados esta em: %LOG%
echo   - Para ver o erro de abertura: abrir_localizador.bat /console
echo.
goto :fim

:semprograma
echo [ERRO] Nao achei o localizador_placas.py nesta pasta.
echo Coloque este arquivo na mesma pasta do localizador_placas.py e rode de novo.
goto :fim

:semPython
echo.
echo [ERRO] Nao consegui encontrar nem instalar o Python 3.12.
echo Instale-o manualmente em https://www.python.org/downloads/windows/ e rode este arquivo de novo.
goto :fim

:semTk
echo.
echo [ERRO] O Python 3.12 encontrado nao tem o tkinter, que e a janela do programa.
echo Reinstale o Python 3.12 pelo instalador do python.org e deixe marcada a opcao "tcl/tk and IDLE".
goto :fim

:falhaVenv
echo.
echo [ERRO] Nao consegui criar o ambiente do programa em: %VENV%
echo Rode de novo com: abrir_localizador.bat /refazer
goto :fim

:falhaPip
echo.
echo [ERRO] Nao consegui atualizar o pip. Confira a internet ou o proxy e tente de novo.
goto :fim

:fim
echo.
pause
endlocal
exit /b 0

rem ====================== sub-rotinas ======================

:acharpython
set "BASEPY="
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 for /f "delims=" %%P in ('py -3.12 -c "import sys;print(sys.executable)"') do set "BASEPY=%%P"
if defined BASEPY exit /b 0
for %%P in ("%LocalAppData%\Programs\Python\Python312\python.exe" "C:\Python312\python.exe") do call :tentarcaminho "%%~P"
exit /b 0

:tentarcaminho
if defined BASEPY exit /b 0
if exist "%~1" set "BASEPY=%~1"
exit /b 0

:instalarpython
where winget >nul 2>&1
if errorlevel 1 goto :semWinget
echo.
echo Instalando o Python 3.12 pelo winget. Se aparecer um pedido de permissao, aceite.
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
exit /b 0
:semWinget
echo.
echo O winget nao esta disponivel neste computador. Instale o Python 3.12 manualmente:
echo   1. Abra https://www.python.org/downloads/windows/ e baixe o Python 3.12 de 64 bits.
echo   2. Na instalacao, marque "Add python.exe to PATH" e deixe "tcl/tk and IDLE" marcado.
echo   3. Depois rode este arquivo de novo.
start "" "https://www.python.org/downloads/windows/"
exit /b 1

:umpacote
echo Instalando %~1 ...
"%PY%" -m pip install --upgrade "%~1"
if errorlevel 1 echo [AVISO] Nao consegui instalar %~1
exit /b 0

:testarmodulo
"%PY%" -c "import %~1" >nul 2>&1
if errorlevel 1 goto :modFalhou
echo   [OK]     %~1
exit /b 0
:modFalhou
echo   [FALHOU] %~1
set "FALTA=1"
exit /b 0
