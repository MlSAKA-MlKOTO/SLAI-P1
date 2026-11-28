@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
echo [ShopShield v2] 正在运行 6大方法 x 24深水区场景 + 跨模型缩放红蓝对抗评测...
"%~dp0.venv\Scripts\python.exe" -u -m shopshield.benchmark --k 2 --workers 12
pause
