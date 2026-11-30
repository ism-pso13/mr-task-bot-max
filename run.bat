@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Не найдено виртуальное окружение. Сначала запустите install.bat
    pause
    exit /b 1
)

if not exist ".env" (
    echo Нет файла .env. Скопируйте .env.example в .env и впишите MAX_BOT_TOKEN.
    pause
    exit /b 1
)

echo Запуск бота. Остановка — Ctrl+C.
call .venv\Scripts\python.exe bot.py
pause
