@echo off
echo ============================================
echo   GEO Analyzer - avvio in locale
echo ============================================
echo.

py -3.12 --version >nul 2>&1
if errorlevel 1 (
    echo ERRORE: non trovo Python 3.12 sul tuo computer.
    echo Scarica e installa Python 3.12 da:
    echo https://www.python.org/downloads/release/python-3127/
    echo ^(scegli "Windows installer ^(64-bit^)" in fondo alla pagina^)
    echo Durante l'installazione spunta "Add python.exe to PATH".
    echo Poi rilancia questo file.
    pause
    exit /b 1
)

echo 1/3 - Installazione delle librerie Python ^(con Python 3.12^)...
py -3.12 -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERRORE durante l'installazione delle librerie. Copia il messaggio sopra e chiedi aiuto.
    pause
    exit /b 1
)

echo.
echo 2/3 - Download del browser per l'analisi ^(la prima volta puo' richiedere qualche minuto^)...
py -3.12 -m playwright install chromium

echo.
echo 3/3 - Avvio del server locale...
echo Tra qualche secondo si aprira' il browser su http://localhost:8000
echo Per fermare il programma, chiudi questa finestra o premi CTRL+C.
echo.
start http://localhost:8000
py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
