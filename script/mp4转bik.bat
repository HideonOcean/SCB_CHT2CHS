@echo off
chcp 65001 >nul
rem 把 MP4 拖到本文件上，即可回封为游戏用的 Bink 1（BIKi）。
rem 输出默认与 MP4 同目录、同名 .bik；需要指定路径请用命令行 --out。
python "%~dp0mp4_to_bik.py" %*
if errorlevel 1 pause
