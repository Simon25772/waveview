Waveform Studio 0.5.0 用于浏览和测量模拟、数字仿真波形。可从内置示例开始，或打开自己的 RAW、VCD、HSPICE、Touchstone 文件。支持双游标读数、波形计算、眼图和会话保存。

| 下载 | 使用方式 |
| --- | --- |
| macOS Apple Silicon · arm64 | 解压 ZIP，打开 Waveform Studio.app |
| macOS Intel · x86_64 | 解压 ZIP，打开 Waveform Studio.app |
| Windows x64 | 解压整个 ZIP，双击 Waveform Studio.cmd。命令行使用 waveview.cmd |
| Linux x86-64 | 解压 tar.gz，在解压目录运行 ./waveview。远程显示可通过 SSH X11 转发 |

各包随附 Python 与 Tcl/Tk。macOS 应用使用 ad-hoc 签名，尚无 Apple 公证。Linux 位图和 PDF 导出依赖系统的 GdkPixbuf 与 SVG loader。FSDB、VPD 等专有格式需要另行配置相应工具及许可。下载可用附带的 SHA256SUMS.txt 校验。
