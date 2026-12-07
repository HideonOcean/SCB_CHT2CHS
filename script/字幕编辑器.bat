@echo off
chcp 65001 >nul
rem 把 UMDs 文件夹拖到本文件上即可打开；也可以直接双击后选择文件夹。
python "%~dp0subtitle_editor.py" %*
if errorlevel 1 pause
