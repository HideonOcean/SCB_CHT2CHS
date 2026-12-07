SCBL 字幕编辑器（独立 EXE）
============================

文件：
  SCBL字幕编辑器.exe    PyInstaller onefile + windowed（无控制台窗口）

使用：
  1. 双击 exe，点“打开 UMDs 文件夹”，选择游戏/副本的 src\SYSTEM\UMDs；
  2. 或把 UMDs 文件夹直接拖到 exe 上（Windows 会把文件夹路径作为参数传入）。

界面：
  左侧：只列出含字幕条目（tempconversationcht.xml / tempmapcht.xml）的 UMD；
  右侧：表格列 # / Name(File) / ID / Mood / Text；
        双击单元格直接编辑；选中行后可在下方编辑框改 Text；
  按钮：保存当前文件 = 重建该 UMD 并写回，首次保存生成 *.umd.bak。

注意：
  * 只修改 Version="Chinese Traditional" 的 <Local Text="...">；
  * 保存会直接覆盖所选 UMD，请先备份或使用副本；
  * 扫描缓存写在系统临时目录，不会写进 UMDs 文件夹；
  * 若启动失败，错误日志在本 exe 同目录的 subtitle_editor_error.txt。

运行环境：
  * Windows 10 / 11 64 位；
  * 不依赖 Python，所需运行库已打包在 exe 内；
  * 可复制到任意目录（含中文/空格路径）使用；杀毒软件若误报请手动放行；
  * 自检：SCBL字幕编辑器.exe <UMDs 文件夹> --selftest
    结果写到同目录 subtitle_editor_selftest.txt。

来源：
  script/subtitle_editor.py + script/umd_io.py
  （PyInstaller --onefile --noconsole）
  SHA-256: faffd53951f23ef90db951bc906effa3720356a76e75581e75ea5353a8e25e5e
  大小: 11,403,031 B
