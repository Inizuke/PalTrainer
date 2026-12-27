@echo off
setlocal
title Palworld Trainer
set "code=%~dp0"
if exist "%~dp0programm\starter.py" set "code=%~dp0programm\"
if not exist "%code%starter.py" goto unzip
cd /d "%code%"
echo "%~dp0" | findstr ";" >nul && goto badpath

rem Mitgeliefertes Python: laeuft ohne Installation
if exist "%~dp0python\pythonw.exe" (
    start "" "%~dp0python\pythonw.exe" starter.py %*
    exit /b
)

rem Sonst das Python dieses Rechners
where python >nul 2>nul || goto nopython
python -c "import sys, tkinter; sys.exit(sys.version_info < (3, 10))" >nul 2>nul || goto nopython
python -c "import pymem, numpy, PIL" >nul 2>nul && goto run
echo Downloading three libraries once, this takes a moment ...
echo Einmalig werden drei Bibliotheken geladen, das dauert einen Moment ...
python -m pip install --user pymem numpy pillow || goto nolibs
:run
start "" pythonw starter.py %*
exit /b

:unzip
echo Please extract the whole ZIP first (right-click, "Extract All"), then run start.bat from the new folder.
echo Bitte zuerst das ganze ZIP entpacken (Rechtsklick, "Alle extrahieren") und dann start.bat aus dem neuen Ordner starten.
goto wait
:badpath
echo A folder name contains a semicolon, which Python cannot handle. Please rename it or extract the ZIP somewhere else.
echo Im Namen eines Ordners steckt ein Semikolon, damit kommt Python nicht zurecht. Bitte umbenennen oder woandershin entpacken.
goto wait
:nopython
echo Python 3.10 or newer is missing. The easiest way is the full trainer package, which includes it.
echo Or install Python from https://www.python.org/downloads/ and run start.bat again.
echo.
echo Es fehlt Python ab Version 3.10. Am einfachsten das vollstaendige Trainer-Paket nehmen, dort ist es dabei.
echo Oder Python von https://www.python.org/downloads/ installieren und start.bat noch einmal starten.
goto wait
:nolibs
echo The libraries could not be downloaded. Please check your internet connection and try again.
echo Die Bibliotheken liessen sich nicht laden. Bitte Internetverbindung pruefen und noch einmal starten.
:wait
echo.
pause
