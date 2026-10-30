@echo off
REM Builds JointRestraintCounter.exe. Needs Python 3.11 or 3.12 from python.org on THIS build machine only.
REM The finished .exe runs on any Windows 10/11 PC with nothing installed.
cd /d "%~dp0"
python -m venv .buildenv || goto :err
call .buildenv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt || goto :err
pyinstaller --noconfirm --onefile --name JointRestraintCounter ^
  --add-data "restraintcalc\web;web" ^
  --collect-all pypdfium2 --collect-all pypdfium2_raw --collect-data pdfminer --collect-data reportlab ^
  run_app.py || goto :err
echo.
echo Done: dist\JointRestraintCounter.exe
pause
exit /b 0
:err
echo Build failed - see the messages above.
pause
exit /b 1
