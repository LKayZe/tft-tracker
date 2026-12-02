@echo off
cd /d "%~dp0"
if not exist .env (
    echo Le fichier .env est manquant : copie .env.example en .env et remplis-le.
    pause
    exit /b 1
)
if not exist .venv (
    echo Creation de l'environnement Python...
    py -3 -m venv .venv || python -m venv .venv
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt
) else (
    call .venv\Scripts\activate.bat
)
python bot.py
pause
