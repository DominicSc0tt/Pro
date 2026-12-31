@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Запуск приложения Pro

rem Запуск приложения через окружение проекта (env), системный Python не нужен.
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

if not exist "%ROOT%\env\Scripts\pythonw.exe" (
    echo [ОШИБКА] Не найдено окружение env.
    echo Сначала запустите Установка_на_новом_ПК.bat
    echo Если окружение потеряно - создайте его заново этим же файлом.
    pause
    exit /b 1
)

start "" "%ROOT%\env\Scripts\pythonw.exe" "%ROOT%\main.py"
endlocal
