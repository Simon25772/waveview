# Waveform Studio for Windows x64

解压整个 ZIP 到本地目录，双击 **Waveform Studio.cmd**。在「文件 → 打开波形…」中选择仿真结果，或打开 `examples` 里的模拟和数字示例。随包提供 Python、Tcl/Tk 和位图渲染库。

在 PowerShell 中可以执行：

```powershell
.\waveview.cmd --version
.\waveview.cmd ".\examples\ramp.raw"
.\waveview.cmd -ace_no_gui ".\measure.tcl"
```

PNG、JPEG、BMP 和多图 PDF 可以从桌面菜单导出。在 Windows 上将 PDF 保存到本地后，可用系统 PDF 阅读器打印。厂商专有格式转换需要相应的 EDA 工具和许可。此包的自动化入口覆盖 Tcl；Perl ACE 的可用平台见项目兼容性说明。

Python 运行时的许可文件放在 `runtime` 内。附带的 resvg-py、Pillow 和 PSF 读取组件的许可随各自的软件包保留。
