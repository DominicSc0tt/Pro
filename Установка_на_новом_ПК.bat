@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Установка Pro на новом компьютере

rem Папка проекта = папка, где лежит этот файл
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

echo ============================================================
echo  Установка приложения Pro на новом компьютере
echo ============================================================
echo  Папка: %ROOT%
echo.

if not exist "%ROOT%\main.py" (
    echo [ОШИБКА] В этой папке нет main.py.
    echo Распакуйте Pro.zip в папку без пробелов, например C:\Pro,
    echo и запустите этот файл из неё.
    pause
    exit /b 1
)

rem --- Поиск Python ---
set "PY="
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [ОШИБКА] Python не найден.
    echo Установите Python 3.10 или новее с сайта python.org
    echo и при установке отметьте "Add python.exe to PATH".
    echo После установки закройте это окно и запустите файл снова.
    pause
    exit /b 1
)

for /f "tokens=2" %%V in ('%PY% --version 2^>^&1') do set "PYVER=%%V"
echo Найден Python %PYVER%

rem --- Шаг 1: виртуальное окружение ---
if exist "%ROOT%\env\Scripts\python.exe" (
    echo [1/3] Окружение env уже есть - использую его.
) else (
    echo [1/3] Создаю виртуальное окружение env ...
    %PY% -m venv "%ROOT%\env"
    if not exist "%ROOT%\env\Scripts\python.exe" (
        echo [ОШИБКА] Не удалось создать окружение env.
        pause
        exit /b 1
    )
)

set "PYENV=%ROOT%\env\Scripts\python.exe"

rem --- Шаг 2: зависимости ---
echo [2/3] Устанавливаю зависимости из requirements.txt ...
"%PYENV%" -m pip install --disable-pip-version-check -r "%ROOT%\requirements.txt"
if errorlevel 1 (
    echo.
    echo Официальный PyPI недоступен - пробую зеркало pypi.tuna.tsinghua.edu.cn ...
    "%PYENV%" -m pip install --disable-pip-version-check -r "%ROOT%\requirements.txt" --index-url https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось установить зависимости.
        echo Проверьте подключение к интернету и запустите файл снова.
        pause
        exit /b 1
    )
)

rem --- Шаг 3: автотесты ---
echo [3/3] Проверяю установку автотестами ...
set "FAIL=0"
set "LOG=%TEMP%\pro_install_tests.log"
if exist "%LOG%" del /f /q "%LOG%"
for %%T in (test_shift_codes test_position_norms test_snils test_vacations test_people_export test_people_page test_production_calendar) do (
    if exist "%ROOT%\tests\%%T.py" (
        "%PYENV%" "%ROOT%\tests\%%T.py" >> "%LOG%" 2>&1
        if errorlevel 1 (
            echo   %%T - ОШИБКА
            set "FAIL=1"
        ) else (
            echo   %%T - ок
        )
    )
)

if "%FAIL%"=="1" (
    echo.
    echo [ВНИМАНИЕ] Не все автотесты прошли. Подробности в файле:
    echo   %LOG%
) else (
    echo.
    echo Все автотесты пройдены.
)

echo.
echo ============================================================
echo  Установка завершена.
echo  Запуск приложения: Запуск_приложения.bat
echo ============================================================
echo.
echo После переноса проверьте в "Настройки приложения":
echo   - шаблон табеля Т-12: путь к файлу {{Подразделение}}.xlsx
echo     в папке проекта;
echo   - вкладка "Почта": папку для писем и путь к UnRAR.exe;
echo   - пароли почты вводятся заново.
echo.
pause
endlocal
