SC6_Disclaimer.bik 视频说明
===========================

原始文件
--------
E:\SteamLibrary\steamapps\common\Tom Clancy's Splinter Cell Blacklist\data\Videos\cht\SC6_Disclaimer.bik

  大小     651,288 B
  格式     RAD Game Tools Bink 1，魔数 BIKi
  画面     1280 × 720，30 fps，120 帧，4.00 秒
  音频     无
  内容     黑底白字，仅一段繁体免责声明，没有其它画面元素

Bink 是私有视频格式，由游戏内 Bink SDK 直接解码，不是 MP4/AVI。

本目录文件
----------
1. SC6_CHS.mp4
   手工编辑的简体版：H.264 1280×720 / 30fps / 119 帧 / 3.97s，带 AAC 立体声。
   这是回封的源文件。

2. SC6_Disclaimer.bik
   由 SC6_CHS.mp4 回封的游戏用 Bink 1（简体）：
     773,044 B / BIKi / 1280×720 / 30fps / 120 帧 / 无音轨
     SHA-256 9be2fc018604e3f881784c14f30e4db6140380a21a6e16d1cf5557a1712c62c0
   参数与游戏原文件一致（音频已去掉，与原版相同）。
   已解码核对：画面为简体白字黑底，可正常播放。

3. SC6_Disclaimer.mp4
   原版繁体视频解码（46,905 B），供对照。

回封工具
--------
  script\mp4转bik.bat      把 MP4 文件直接拖到本文件上即可。
  script\bik转mp4.bat      把 BIK 文件拖上去，解码成可编辑的 MP4。

  python script\mp4_to_bik.py 输入.mp4 --out 输出.bik
  python script\bik_to_mp4.py 输入.bik --out 输出.mp4
      命令行方式；--verify 会再做一次解码校验。

流程：
  MP4 --ffmpeg--> 未压缩 AVI --RADVideo Binkc /V100--> BIKi
  BIK --RADVideo binkconv--> 未压缩 AVI --ffmpeg--> H.264 MP4

实现要点：
  * RAD 工具不支持中文路径，也不认 "/" 分隔符（会把参数当成开关，窗口空转），
    脚本自动把输入复制到纯 ASCII 临时目录，并用反斜杠路径调用。
  * Binkc / binkconv 完成后不会自动退出，会停在窗口里；脚本通过
    “输出大小 + 进程 CPU 时间连续稳定”判断完成，然后结束进程。
  * Bink 1 压缩会丢掉输入的最后一帧（实测 n 帧 -> n-1 帧），脚本在 AVI 末尾
    补 1 帧克隆，保证输出 120 帧，与游戏原文件一致。
  * 默认去掉音轨（/N-1），与原视频一致；需要保留时加 --keep-audio。
  * 依赖：RAD Video Tools、ffmpeg/ffprobe（路径见脚本头部常量，
    也可用 SCBL_RADVIDEO / SCBL_FFMPEG / SCBL_FFPROBE 指定）。

部署
----
FusionFix 的 update **不能**覆盖这个视频：
  * 视频由 Bink SDK 的 BinkOpen 直接按磁盘路径打开，不经过游戏 FFileManager；
  * 游戏请求 ..\..\data\Videos\...，update 根 src\SYSTEM\update 拼不到游戏根的
    data\Videos，不存在能命中的 update 路径。

所以只能直接替换原文件：
  1. 备份 data\Videos\cht\SC6_Disclaimer.bik
  2. 用本目录的 SC6_Disclaimer.bik 覆盖同名文件
  3. 回滚：恢复备份

发布包 out\CHS\游戏根目录\ 下已包含：
  data\Videos\cht\SC6_Disclaimer.bik
与 src\SYSTEM 一起合并到游戏根目录即可。
