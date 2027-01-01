@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Упаковка проекта Pro для переноса

rem Папка проекта = папка, где лежит этот файл (путь не зависит от места установки)
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "STAGE=%TEMP%\Pro_package_staging"
set "ZIP=%ROOT%\Pro.zip"

if not exist "%ROOT%\main.py" (
    echo [ОШИБКА] Рядом с этим файлом нет main.py.
    echo Запускайте батник из папки проекта Pro.
    pause
    exit /b 1
)

echo ============================================================
echo  Упаковка проекта Pro для переноса на другой компьютер
echo ============================================================
echo  Папка проекта: %ROOT%
echo.

if exist "%STAGE%" rd /s /q "%STAGE%"
mkdir "%STAGE%"

echo [1/4] Копирую файлы из корня ...
for %%F in (main.py requirements.txt database.db .gitignore .gitattributes) do (
    if exist "%ROOT%\%%F" copy /y "%ROOT%\%%F" "%STAGE%\" >nul
)
for %%F in ("%ROOT%\README_*.txt") do if exist "%%~fF" copy /y "%%~fF" "%STAGE%\" >nul
for %%F in ("%ROOT%\*.md") do if exist "%%~fF" copy /y "%%~fF" "%STAGE%\" >nul
for %%F in ("%ROOT%\*.bat") do if exist "%%~fF" copy /y "%%~fF" "%STAGE%\" >nul
if exist "%ROOT%\{{Подразделение}}.xlsx" copy /y "%ROOT%\{{Подразделение}}.xlsx" "%STAGE%\" >nul

echo [2/4] Копирую папки app, tests, calendar_data, documents_storage ...
for %%D in (app tests calendar_data documents_storage) do (
    if exist "%ROOT%\%%D" (
        robocopy "%ROOT%\%%D" "%STAGE%\%%D" /E /XD __pycache__ .pytest_cache /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NC /NS >nul
        if errorlevel 8 (
            echo [ОШИБКА] Не удалось скопировать папку %%D
            rd /s /q "%STAGE%" >nul 2>nul
            pause
            exit /b 1
        )
        ver >nul
    ) else (
        echo   - папки %%D нет, пропускаю
    )
)

echo [3/4] Создаю архив Pro.zip ...
if exist "%ZIP%" del /f /q "%ZIP%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%ZIP%' -CompressionLevel Optimal -Force"
if errorlevel 1 (
    echo [ОШИБКА] Не удалось создать архив Pro.zip
    rd /s /q "%STAGE%" >nul 2>nul
    pause
    exit /b 1
)

echo [4/4] Проверяю архив ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.IO.Compression.FileSystem; $z = [System.IO.Compression.ZipFile]::OpenRead('%ZIP%'); Write-Host ('  файлов в архиве: ' + $z.Entries.Count); $z.Dispose()"

rd /s /q "%STAGE%" >nul 2>nul

echo.
echo Готово! Архив для переноса: %ZIP%
for %%F in ("%ZIP%") do echo Размер: %%~zF байт
echo.
echo Что делать дальше:
echo   1. Скопируйте Pro.zip на другой компьютер.
echo   2. Распакуйте его в папку без пробелов, например C:\Pro
echo   3. Запустите там Установка_на_новом_ПК.bat
echo.
echo В архив не входят, создаются заново на новом ПК: env\, .git\,
echo armgs_session\, backups\ (ежедневные копии database.db), логи,
echo кэш Python, папка 123\ и рабочие файлы Excel.
echo.
pause
endlocal
