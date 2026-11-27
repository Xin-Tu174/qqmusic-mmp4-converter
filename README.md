# qqmusic-mmp4-converter

[![Release](https://img.shields.io/github/v/release/Xin-Tu174/qqmusic-mmp4-converter?label=release&color=blue)](https://github.com/Xin-Tu174/qqmusic-mmp4-converter/releases/latest)
[![Download](https://img.shields.io/badge/download-win64%20zip-2ea44f)](https://github.com/Xin-Tu174/qqmusic-mmp4-converter/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)](#使用前提)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

把 QQ 音乐下载的加密音频（`.mmp4` / `.mgg` / `.mflac`）批量转成标准 MP3。

**下载即用**：下载 Release 里的 zip → 解压 → 双击 `QQMusicMP3.exe`。不需要安装 Python、不需要另外装 FFmpeg。

![界面截图](assets/screenshot.png)

## 特性

| | |
|---|---|
| 输入 | `.mmp4` / `.mgg` / `.mflac`，单文件、多选或整个目录递归 |
| 输出 | MP3（320k / 256k / 192k / 128k，立体声 48 kHz），可选统一输出目录 |
| 批量 | 多线程并发（默认 = CPU 核数，上限 6），逐文件状态、进度、日志、可中止 |
| 拖拽即转 | 把文件或文件夹拖到 exe / 快捷方式图标上，加 `--auto` 参数即可自动开跑 |
| 标签 | 自动写入 ID3v2.3：歌名 / 歌手 / 专辑，来源为同名 `.lrc` 的 `[ti:]/[ar:]/[al:]`，缺失时回退文件名 |
| 性能 | 数据层解密改成原生实现（比纯 Python 快 ~25×），Hi-Res 大文件也能秒解 |
| 形态 | 免安装单目录；同一套内核提供 `--cli` 供脚本化批处理 |

## 使用前提

- Windows 10/11 x64
- **QQ 音乐桌面版已启动并登录** —— 程序从 `QQMusic.exe` 进程内存读取 `authst`，再向官方接口换取该曲目的 `ekey`；全程在本机完成，不上传音频文件
- 本程序与 QQ 音乐保持相同权限级别（都普通运行，或都管理员运行）

## 使用

1. 双击 `QQMusicMP3.exe`
2. 左上「添加文件…」或「添加文件夹…」把加密音频加入输入列表
3. 右侧选择输出方式（源目录 / 指定目录）、码率、并发数，勾选是否写 ID3
4. 点「开始转换」，列表实时显示 `等待中 / 转换中 / 完成 / 失败`，底部日志给细节

输出文件与源文件同名，扩展名 `.mp3`，就在你选的输出目录里。

### 命令行

```powershell
# 批量转换一个目录，输出到指定目录，并发 4，不写标签
.\QQMusicMP3.exe --cli "D:\QQMusic\VipSongsDownload" --outdir "D:\out" --jobs 4 --no-tags

# 图形界面 + 自动开始（等价于把文件拖到程序图标上）
.\QQMusicMP3.exe --auto "D:\QQMusic\VipSongsDownload"
```

无控制台的版本会把输出写到程序目录的 `cli.log`。

## 性能

在 i3-10110U（2 核 4 线程 / 8 GB）实测，5 首、共 417 MB 源文件（含 3 首 Hi-Res FLAC）：

| 方案 | 端到端耗时 |
|---|---|
| 纯 Python 解密 + 串行转码（旧实现） | ≈ 10 分钟 |
| 原生解密 + 并发 4（当前实现） | **39.7 秒** |

单首 320k 的耗时几乎都在 FFmpeg 解码 + LAME 编码（≈13 s，单实例只吃 1~2 线程），
所以批量场景靠并发比调线程参数划算得多（实测 4 并发 = 2.2× 吞吐）。

## 从源码构建

需要 Python 3.8+（含 pip）、以及 .NET Framework 自带的 `csc.exe`（Windows 自带，无需装 VS）：

```powershell
# 1. 编译原生解密器
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /optimize+ `
    /target:exe /platform:x64 /out:bin\qqdec.exe native\qqdec.cs

# 2. 打包
pip install pyinstaller
pyinstaller --noconfirm --clean --onedir --windowed --name QQMusicMP3 `
    --icon assets\app.ico --version-file version_info.txt `
    --add-data "vendor;vendor" --add-data "bin;bin" `
    --hidden-import plistlib --hidden-import struct --hidden-import base64 app.py
```

或者直接跑 `build.ps1`（一条命令完成：编译 → 打包 → 出 `dist\qqmusic-mmp4-converter-<ver>-win64.zip`）。

不想打包也可以直接跑源码：`python app.py`（需要本机 Python 与 `bin\ffmpeg.exe`）。

## 目录结构

```
app.py             GUI + CLI 入口
core.py            解密/转码内核（线程安全）、ID3 写入、标签推断
native/qqdec.cs    原生解密器源码（csc 编译为 bin/qqdec.exe）
vendor/qmunlock/   musicex 格式解析与密钥推导（第三方，MIT）
bin/ffmpeg.exe     转码用 FFmpeg（LGPL 构建，含 libmp3lame）
bin/FFMPEG-SOURCE.txt  FFmpeg 版本、编译参数与源码获取方式
assets/            图标与截图
version_info.txt   Windows 版本资源
build.ps1          一键构建脚本
```

## 常见问题

| 现象 | 处理 |
|---|---|
| 没有发现运行中的 QQ 音乐 | 启动并登录 QQ 音乐后重试 |
| 无法读取 QQ 音乐进程内存 | 让本程序和 QQ 音乐权限一致（都普通 / 都管理员） |
| ekey 获取失败 | 登录态过期（约 22 小时），在 QQ 音乐里重新登录 |
| 文件被跳过、提示不是 musicex | 只处理 musicex 加密容器，明文音频不需要转换 |
| 杀软误报 | PyInstaller 打包程序的常见误报，可加信任，或按上文从源码构建 |
| 想换 codec / 采样率 | 只调用 `ffmpeg -i in -vn -ac 2 -ar 48000 -c:a libmp3lame -b:a <bitrate> out.mp3`，可自行替换 `bin/ffmpeg.exe` |

## 免责声明

本项目仅用于**把自己已购买或已下载到本地的文件**转换为通用格式，方便在任意播放器上播放。
请勿用于传播或二次分发受版权保护的内容；使用请遵守音乐平台的服务条款与当地法律。

## 许可

本项目代码以 [MIT](LICENSE) 发布。发行包内含第三方二进制，各自遵循其原许可证：

- [qmunlock](https://github.com/mary20050520/qmunlock) —— musicex 格式与密钥推导（MIT）
- [FFmpeg](https://ffmpeg.org/) 8.0.1 —— LGPL v2.1+ 构建（`--disable-gpl --disable-nonfree`），含 libmp3lame（LGPL v2.0+）
- Python / Tcl-Tk 运行时（PyInstaller 打包）

完整声明见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)，FFmpeg 构建参数与源码获取方式见 [bin/FFMPEG-SOURCE.txt](bin/FFMPEG-SOURCE.txt)。