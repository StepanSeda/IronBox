@echo off
cd /d "%~dp0"
pip install -r requirements.txt
set FLASK_DEBUG=1
start "" http://127.0.0.1:5000
python app.py
pause
