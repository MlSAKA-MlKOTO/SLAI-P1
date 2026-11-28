@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PATH=C:\Program Files\nodejs;%~dp0.venv\Scripts;%PATH%
echo [ShopShield] 正在启动双栏可视化演示工作台 http://127.0.0.1:8088 ...
start "" http://127.0.0.1:8088
"%~dp0.venv\Scripts\python.exe" -m uvicorn shopshield.server:app --host 127.0.0.1 --port 8088
