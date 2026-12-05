@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="

rem 1) лаунчер py (ставится вместе с Python)
py -3 --version >nul 2>nul && set "PY=py -3"

rem 2) обычный python (заглушка Microsoft Store не пройдёт проверку)
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)

rem 3) поиск в стандартных папках установки
if not defined PY (
  for /d %%D in ("%LocalAppData%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do (
    if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
  )
)

if not defined PY (
  echo Python не найден.
  echo Скачай: https://www.python.org/downloads/
  echo При установке отметь галочку "Add python.exe to PATH".
  echo.
  echo Нажми любую клавишу, чтобы открыть страницу скачивания.
  pause >nul
  start https://www.python.org/downloads/
  exit /b
)

echo Использую: %PY%
%PY% -m pip install --upgrade pymobiledevice3 paramiko
%PY% ipa_installer.py
if errorlevel 1 pause
