@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
echo [ShopShield Arena] 正在运行零食数码小店 18 场景跨模型红蓝攻防评测...
"%~dp0.venv\Scripts\python.exe" -u -m shopshield.arena.run_bench --workers 12
pause
