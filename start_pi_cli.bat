@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PATH=C:\Program Files\nodejs;%~dp0.venv\Scripts;%PATH%
for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if "%%A"=="OPENAI_API_KEY" set OPENAI_API_KEY=%%B
)
echo [ShopShield v2] 正在启动原生 pi 终端智能体 (--no-tools + .pi/SYSTEM.md + .pi/skills + shop-shield.ts)...
npx pi --no-tools --provider rtime --model gpt-6.1-sol -e .pi/extensions/shop-shield.ts
