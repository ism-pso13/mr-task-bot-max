@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo  MR Task Bot для MAX — установка
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден в PATH. Установите Python 3.11+ и повторите.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo Создаю виртуальное окружение...
    python -m venv .venv
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось создать venv.
        pause
        exit /b 1
    )
)

echo Устанавливаю зависимости...
call .venv\Scripts\python.exe -m pip install --upgrade pip >nul
call .venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ОШИБКА] Не удалось установить зависимости.
    pause
    exit /b 1
)

if not exist ".env" (
    copy /y ".env.example" ".env" >nul
    echo Создан файл .env — впишите в него MAX_BOT_TOKEN.
) else (
    echo Файл .env уже существует, не трогаю.
)

echo.
echo Проверка конфигурации:
call .venv\Scripts\python.exe bot.py --check

echo.
echo Готово. Запуск: run.bat
pause
