@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================
echo   czbooks 小说工具 - 一键启动
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Python。
    echo.
    echo 请先安装 Python：
    echo   1. 打开 https://www.python.org/downloads/
    echo   2. 下载并安装，安装时勾选 "Add Python to PATH"
    echo   3. 安装完成后，重新双击本文件
    echo.
    pause
    exit /b 1
)

echo [1/2] 正在检查并安装依赖（首次可能稍慢）...
python -m pip install -r requirements.txt -q
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
)

echo [2/2] 正在启动程序...
echo.
python main.py

if errorlevel 1 (
    echo.
    echo [错误] 程序启动失败。
    pause
)
