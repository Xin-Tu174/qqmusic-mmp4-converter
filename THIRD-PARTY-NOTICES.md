# Third-Party Notices / 第三方组件声明

本项目（qqmusic-mmp4-converter）自身代码以 [MIT](LICENSE) 许可发布。
以下组件随发行包一同分发，各自遵循其原始许可证。

---

## 1. qmunlock

- 用途：`musicex` 容器解析、`ekey` 推导、QMC2 数据层解密算法参考实现
- 来源：https://github.com/mary20050520/qmunlock
- 许可证：MIT
- 本仓库位置：`vendor/qmunlock/**`（附原始 `LICENSE`）
- 说明：本项目在此基础上增加了原生解密器（`native/qqdec.cs`）、批量流水线、ID3 写入与图形界面

## 2. FFmpeg 8.0.1

- 用途：音频解码（E-AC-3 / FLAC / AAC / ALAC / Vorbis）与 MP3 编码
- 来源：https://ffmpeg.org/
- 许可证：**LGPL v2.1 或更高版本**
  （该构建使用 `--disable-gpl --disable-nonfree`，因此不涉及 GPL 部分）
- 本仓库位置：`bin/ffmpeg.exe`
- 构建参数、源码获取方式与替换说明：见 [`bin/FFMPEG-SOURCE.txt`](bin/FFMPEG-SOURCE.txt)
- 该二进制为静态链接构建；如需重新链接，可按 `FFMPEG-SOURCE.txt` 中的参数与源码自行构建等价二进制

## 3. LAME (libmp3lame)

- 用途：MP3 编码器，随上述 FFmpeg 静态链接
- 来源：https://lame.sourceforge.io/
- 许可证：LGPL v2.0 或更高版本
- 许可证文本：`bin/COPYING.LAME`

## 4. Python / Tcl-Tk 运行时

- 用途：由 PyInstaller 打包进发行包，提供解释器与 GUI 运行时
- 来源：https://www.python.org/ ，https://www.tcl.tk/
- 许可证：PSF License / Tcl-Tk License

## 5. PyInstaller

- 用途：仅用于构建阶段打包（其 bootloader 会嵌入发行包）
- 来源：https://pyinstaller.org/
- 许可证：GPL v2 with exception（其例外条款允许打包专有/其他许可程序并自由分发）

---

## 合规说明

- 发行包（Release 中的 zip）包含上述第三方二进制。若你再次分发本项目的发行包，
  请一并保留 `LICENSE`、本文件、`bin/COPYING.LAME` 与 `bin/FFMPEG-SOURCE.txt`。
- 本项目不包含任何受 DRM 保护内容的破解密钥；解密所需的 `ekey` 由用户本机已登录的
  QQ 音乐客户端动态换取，不随程序分发。