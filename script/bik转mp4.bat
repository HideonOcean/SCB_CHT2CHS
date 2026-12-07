@echo off
chcp 65001 >nul
rem 把 BIK 拖到本文件上，即可解码成可编辑的 H.264 MP4。
rem 输出默认与 BIK 同目录、同名 .mp4；需要指定路径请用命令行 --out。
python "%~dp0bik_to_mp4.py" %*
if errorlevel 1 pause
