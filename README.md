# Waveform Studio

Waveform Studio 是模拟与数字仿真波形查看器，可以浏览信号层级、叠加曲线、放置双游标、测量边沿与频率，以及保存和重开会话。支持通过 Tcl 或 Perl 执行一部分 WaveView ACE 命令。

## Rust 桌面版

`native/` 包含 0.6.0-alpha.4 的 Rust 实现。桌面版使用 egui，Linux 的 SSH 会话使用 Tk 8.6 或更新版本通过 X11 显示。文件解析、视图索引、分析、导出和 ACE 回调均在 Rust 进程中执行。打开和运行波形无需 Python。带许可证的文件格式使用本机相应的厂商转换器。

在仓库根目录构建并打开波形：

```sh
cargo build --locked --release --manifest-path native/Cargo.toml
native/target/release/waveview-rust tests/reference/ramp.raw
```

在 FourStar 已安装的账号中，使用 `ssh -Y FourStar` 登录后，运行 `~/.local/bin/waveview-rust /path/to/result.raw`。省略路径可打开交互示例。从「文件」菜单打开普通波形后，在左上文件树选择层级，在下方列表双击信号或将多选信号拖入右侧绘图区。命令行直接传文件会快速预览前四路，打开已保存的会话会恢复原有曲线。在「工具」中可打开波形计算器、测量区间、查看采样和生成 FFT 或眼图。保存为 `.wvs` 会嵌入采样，可带到另一台机器。保存为 `.wvr` 会记录源文件、派生计算和联动视图，适合反复打开同一个工程。

### 比较不同文件里的同名信号

1. 打开不同工况的波形文件，例如 `typical.raw`、`slow.raw`、`fast.raw`。
2. 在左上文件树右键一个文件，选择 **File Grouping**。在弹窗中多选要比较的文件，或点 **All**，再点 **Group → Close**。树里同一组的文件会带相同编号，例如 `(1)`。
3. 展开组内任意文件并选择层级，双击 `v(out)`。所有含有这个完整信号名的成员会在同一面板按各自采样时间叠加，图例标出来源。再双击 `v(in)` 会增加独立面板；缺少该信号的文件会被跳过。
4. 要把新工况加入已有组，在 **File Grouping** 中选择一个旧成员和新文件，再点 **Group**。要单独移出某个工况，选中它后点 **Ungrp**。勾选 **Update plots when adding/removing files to/from a group** 可同步更新已经画出的比较图，这项默认关闭。

`.wvr` 保存分组、源文件引用和比较图，源文件更新后可重新读取。`.wvs` 嵌入当前曲线和分行布局，可复制到其他机器查看。

### 与 b04 对照过的操作

| 操作 | Rust 桌面和 FourStar X11 |
| --- | --- |
| 浏览 RAW / VCD | 文件根的信号列表为空。选择 RAW 的 `toplevel` 可见顶层模拟量。选择 VCD 的 `top` 等作用域列出该层的短名，绘图使用完整名称。 |
| 文件右键菜单 | 在左上树右键一个文件，可用 `Update WDF` 重读该文件，或用 `Close Selected Files` 在清单中选出要关闭的文件。另有多个源文件时可用 `Update All WDF` 和 `Close All`。 |
| 文件标题与路径 | `Show Title` / `Hide Title` 切换整棵树的标题显示，`Edit Title` 编辑所选源的显示标题。`Copy Label` 复制当前标签。`Directory/File Table` 将 `D0` 等目录编号及文件编号映射到完整路径，`WDF Properties` 显示文件属性。 |
| 切换曲线来源 | `Set as Source of Plotted Signals` 在各绘图页按信号全名切换至右键文件。源文件里缺少的信号会从图上移除，其他同名信号保留原绘制顺序。 |
| 添加波形 | 双击一行，或多选信号后拖入绘图区。拖动作用域只添加直属信号，拖动文件根添加整份数据。 |
| 移动游标 | 焦点在波形上时按 `F` / `F9` 前进到下一采样点，`B` 后退到上一采样点。 |
| 移动和缩放 | 左右方向键平移半个视窗。按住 `H` 横向拖动框选，`X` 重置缩放，`Ctrl+U` 撤销，`R` 重做。`Ctrl+T` 适配面板布局并保留横轴范围。 |
| 切换浏览器 | 在「配置」中切换显示，或按 `Ctrl+H`。焦点在搜索框时仍可正常输入文字。 |

在同一 FourStar SSH/X11 连接上，显示同一个 RAW 文件的前四路信号，每路 1,000,001 点，绘图区宽 760 像素。连续缩放 12 次，计时包含 Tk 画布更新和 X11 同步，每帧再逐条检查四路曲线的坐标确实变化。v0.5.0 的单帧中位数为 571 ms，Rust 版为 105 ms，约快 5.4 倍。网络、显示服务器和数据密度都会影响结果。[X11 对比基准](native/benchmarks/x11_compare.py)

在 FourStar 的四路百万点波形上，一次排入 6,000 个缩放输入，早期 Rust 版在 24 秒后仍卡在进程间通信。修复后三轮分别在 0.916、0.912、0.941 秒处理完全部输入并完成保存。窗口会合并连续手势的重绘，仍按输入顺序处理游标、视图和保存操作。

Rust 桌面版支持分屏联动、双游标、计算器、PWL 激励编辑、FFT、眼图和 RF 绘图。可导出 CSV、MATLAB v4、RAW、VCD、PWL 和 SVG、PDF、PNG、JPEG 等图形文件。macOS 发行包包含 Tcl/Tk，Windows 需解压整个目录，Linux 远程显示依赖系统 Tk。Perl 脚本使用本机的 Perl 解释器。

| 常用入口 | 命令 |
| --- | --- |
| 打开波形或会话 | `waveview-rust -wf results.raw` 或 `waveview-rust -x project.wvs` |
| Tcl 图形控制台 | `waveview-rust -console -wf results.raw` |
| Tcl 批处理 / 图形脚本 | `waveview-rust -ace_no_gui measure.tcl -ace_cmd_arg results.raw` 或 `waveview-rust -ace_gui display.tcl` |
| Perl 批处理 / 图形脚本 | `waveview-rust -ace_perl_no_gui measure.pl` 或 `waveview-rust -ace_perl_gui display.pl` |
| 对比并生成报告 | `waveview-rust -compare checks.rule report.csv --fail-on-diff` |
| 使用已授权的本机工具生成 WDF | `waveview-rust -c --vendor-local results.raw` |

对照 b04 实际运行原版得到的结果，49 个 Tcl 脚本有 48 个通过逐字或数值容差比较。剩余的 `catalog_eye.tcl` 可完整运行，22 行中有 7 行与 b04 逐字一致；抖动、眼宽和眼罩判定等仍有差异。在实际 Tk 窗口中枚举 ACE 命令，367 个记录在案的名称中注册了 344 个（93.7%），包含 v0.5 验收过的全部 336 个名称。名称覆盖和脚本比对衡量不同的范围。另已验证 Perl 原版回归和 FourStar 上的实际 X11 窗口操作。部分商业 EDA 联动、未覆盖的 SX 属性和旧版专题工作流仍需独立验收。[ACE 接口清点](native/tests/ace_inventory.rs) ·[数值回归](native/tests/ace_reference.rs) · [图形回归](native/tests/ace_gui_reference.rs) · [交互与测量回归](native/tests/ace_graph_metrics.rs)

在仓库根目录执行以下命令可运行 Rust 测试。第二行需要可用的桌面显示或 Linux 的 Xvfb。通过 `WAVEVIEW_TCL_LIBRARY` 可选择 Tcl 8.6 或 9 的动态库，`WAVEVIEW_WISH` 可选择 Linux 图形终端使用的 wish。

```sh
cargo test --release --locked --manifest-path native/Cargo.toml
cargo test --release --locked --manifest-path native/Cargo.toml -- --ignored
```

## 下载 Rust 预发布版

从 [Rust 0.6.0-alpha.4 发行页](https://github.com/Simon25772/waveview/releases/tag/v0.6.0-alpha.4) 选择平台。macOS 有 Apple 芯片和 Intel 两个包，解压后打开 `Waveform Studio Rust.app`。Windows x64 解压后运行 `waveview-rust.exe`。Linux x86-64 解压后进入目录执行 `./waveview-rust`。macOS 包使用 ad-hoc 签名。

## 下载和运行 v0.5.0

在 [GitHub Releases](https://github.com/Simon25772/waveview/releases) 下载对应系统的发行包。打开应用会显示一个混合信号示例。双击左侧信号即可添加曲线，也可以从「文件 → 打开波形…」选择自己的 RAW、VCD 或 HSPICE 结果。

| 平台 | 发行包名称包含 | 启动方式 |
| --- | --- | --- |
| macOS，Apple 芯片 | `macOS-arm64.zip` | 解压后打开 Waveform Studio.app |
| macOS，Intel | `macOS-x86_64.zip` | 解压后打开 Waveform Studio.app |
| Windows x64 | `windows-x64.zip` | 解压整个文件夹，双击 Waveform Studio.cmd |
| Linux x86-64 | `linux-x86_64.tar.gz` | 解压，进入目录后执行 `./waveview` |

四个发行包均含 Python 和 Tcl/Tk。macOS 包使用 ad-hoc 签名，尚无 Apple 公证。Linux 图形界面需要 X11，位图和 PDF 导出使用系统 GdkPixbuf。

从源码运行需要 Python 3.11 或更高版本及 Tk 8.6。在仓库根目录执行：

```sh
python3 "Waveform Studio.app/Contents/Resources/waveview.py" tests/reference/ramp.raw
```

Linux 服务器支持 SSH X11 转发。在客户端启动 X11 服务（macOS 可使用 XQuartz），用 `ssh -Y user@server` 登录后，在服务器执行安装包中的启动命令。文件选择对话框浏览服务器上的文件。

## 从真实样例开始

从「文件 → 打开波形」打开 [三负载扫描](tests/fixtures/sweep_divider.sw0)，选择 `v(out)`，再打开「视图 → 交互测量面板」。可以直接在轨道上放测量标记，打开另一视图、拖入曲线、联动横轴和游标，或保存为原版可读的 SX。打开 [频率响应](tests/reference/loop.raw) 可以切换到幅相、极坐标或 Smith 圆图。「文件 → 打印多图或保存 PDF」可以把选中的窗口一起排版。

从「文件 → 打开网表与探针」打开 [激励网表](tests/reference/stimuli.sp)。在「网表工具」中提取测量语句、单独保存 PWL 源，或把脉冲、PWL 和直流源转换成可再次打开的激励文件。在「文件 → 电阻寿命角点示例」中可以逐角点检查实际 HSPICE 输出，并导出相对基准的变化。

## 试用双游标和自动测量

1. 打开示例，在信号列表中单击 `clock` 将其高亮，再右键选择「仅显示这些信号」。
2. 在波形图中点击放置 A，切到「游标 B」后再次点击。按住已有游标线左右拖动，可在图上直接调整游标并读取新值。打开「游标吸附采样点」可读出准确的跳变时刻。
3. 点击「测量与计算」，选择「全部数据」。示例时钟的周期为 2 ns，频率为 500 MHz，占空比为 50%。将范围改成「游标 A 与 B 之间」可单独分析一段波形。
4. 在分析窗口顶部将「信号 A」切换为 `input` 或 `response`，再切到「FFT 频谱」打开幅度谱。频谱会出现在主窗口的数据集列表中。

## 试用传播延时与抖动

打开「文件 → 时钟与缓冲器示例」。在「测量与计算 → 时序与抖动」中，信号 A 选 `top.pll.clk`，B 选 `top.buffer.out`，使用上升沿计算，应该得到 13 个配对，平均传播延时为 **0.15 ns**。切换到「时钟抖动 A」并将参考周期设为 **2 ns**，时钟的周期误差应在 **−0.1 至 +0.1 ns** 之间。可以选中测量项打开趋势轨道，或导出每个边沿对应的数值。

## 导入仿真结果

「打开波形…」支持一次选择多个文件。一个文件含多段扫描或多个分析时，可在「数据集」下拉框切换。每个数据集单独保留所选信号、横轴范围、筛选条件和两个游标。

| 输入 | 已实现的范围 |
| --- | --- |
| CSV | 首行列名，首列为非递减横坐标，其余列为数值信号。`time [ns]` 等表头可指定单位。未标注单位的时间按秒处理。也可重新导入本应用导出的样本明细。 |
| VCD | 层级作用域、别名、标量、总线、实数以及 X/Z 状态。支持二进制、八进制、十六进制、有符号/无符号十进制，也可载入总线码值助记符表。 |
| ngspice / LTspice RAW | 常见 ASCII 与小端二进制 RAW。支持瞬态、DC、复数 AC、常见 LTspice FastAccess 布局和多分析文件。按可识别的横轴重置拆分扫描段。 |
| HSPICE POST | POST 9601 / 2001 的常见 ASCII 和二进制结果，包括 `.tr0`、`.ac0`、`.sw0` 和序号后缀。可查看瞬态、DC 扫描和复数 AC 分量。 |
| Spectre 传统二进制 PSF | 自动识别经典 psfbin 的单轴实数 DC、复数 AC 和分窗口实数瞬态。读取库随应用打包，支持 simple 和 windowed 两种已验证布局。 |
| Cadence Spectre PSF ASCII | 单轴瞬态、DC、复数 AC，覆盖分组和按名称记录的数据。可打开 `.psfascii`、`.psf`、`.tran`、`.dc`、`.ac` 及无扩展名的 ASCII 文件。 |
| Touchstone 1.x / 2.0 | 1–32 端口的 S 参数全矩阵文件，支持 RI、MA、DB 编码。可查看 dB、相位、实部和虚部。可读取已验证的噪声块，并按独立数据集显示。 |

实时数据表在「波形 → 数据表」中。选择多条信号后，表格用各轨道采样时刻的并集对齐横轴，模拟量线性插值，数字量保持上一状态。表格支持翻页、定位游标和导出整个区间。

更多输入包括 SPICE PWL、文本或复数数据表、Gzip 压缩的单文件波形、HSPICE 测量表、打印输出、谐波平衡和周期噪声、CSDF、CITIfile，以及 MATLAB v4 数据。FSDB、VPD、PSFXL 和 WDF 可调用相应的厂商转换工具。使用「文件 → 使用 SSH 转换器导入」时，本机会将选定数据及转换必需的配套文件传给用户填写的主机。直接打开文件按本地配置读取。格式的实际验证范围见《兼容性记录》。这台 Mac 的 FST/GHW 使用应用支持目录中的 Python 3.14 虚拟环境与 PyWellen。Vivado WDB 使用同目录下的 wdbcvt，移机时需另行配置。

大规模二进制 RAW 使用按需读取的列，实现中保留源文件的私有快照。数字事件使用紧凑存储，大会话采用分列压缩。模拟曲线按屏幕像素压缩显示，游标和测量仍读取原始样本。

## 浏览和对比

- 在左上层级树选择一个已打开的数据集，展开设计并选择分支，左下列表会显示该分支的信号。可输入名称或通配符缩小范围。
- 默认单击高亮信号，双击、按回车或拖到右侧波形区即可加入绘图。可同时拖入多条，松开的位置决定轨道顺序。实心圆标记已绘制的信号，切换层级不会清除已有轨道。勾选「单击即绘图」可使用直接点选方式。
- 信号列表的右键菜单可添加、移除、仅显示所选信号，或复制完整名称。波形区右键可移出当前轨道、在鼠标位置放置 A/B 游标、清除游标或恢复全范围。
- 滚轮缩放，拖动平移，**Shift 拖动**框选横轴范围。「视图」菜单可输入精确范围，**⌘Z** 撤销最近的缩放或平移。正横轴可使用对数显示。
- 「叠加对比」在同一纵轴绘制多个模拟信号，也可切换为独立面板。数字信号和总线拥有独立轨道。双游标可读取时间差和模拟幅值差。
- 跨文件比较时，在第一个数据集选择信号并点击「加入跨文件对比」，切换到第二个数据集重复操作，再点击「查看对比集合」。可换算的时间单位会自动统一。

## 分析

| 工具 | 用法 |
| --- | --- |
| 自动测量 | 可选全区间、当前可见区间或 A/B 之间。提供极值、峰峰值、时间加权平均、RMS、积分、阈值穿越，以及时域的周期、频率、占空比和 10–90% 边沿时间。可导出测量表。 |
| 传播延时 | 「测量与计算 → 时序与抖动」。选择输入 A、输出 B，可独立设定极性和阈值。每个 A 边沿与下一次同极性 A 之前的第一个有效 B 边沿配对，显示未配对数。 |
| 时钟抖动 | 同一页切至「时钟抖动 A」。可以填写标称周期或使用平均周期，查看周期误差、相邻周期差和 TIE 的均值、RMS、峰峰值、最小及最大值。TIE 在每段连续有效数据的首个边沿对齐参考时钟。支持按游标限制区间、导出逐边沿 CSV 和打开趋势轨道。 |
| 波形计算 | 选择 A、B 两条模拟信号，输入 `A-B`、`dB(A/B)` 等表达式，或选择导数、累积积分。计算结果可作为新轨道继续分析。 |
| FFT | 对时间域模拟信号计算单边峰值幅度谱，可使用 Hann 或矩形窗。默认使用等间隔样本。自适应步长的瞬态结果可启用线性重采样，设置 4 至 262144 个点。 |
| 眼图、直方图、X-Y 图 | 在「分析」菜单打开。眼图按指定周期和偏移折叠可见数据，最多均匀选取 250 个周期。直方图统计样本数。X-Y 图按横坐标对齐两条信号。 |
| Smith 圆图与极坐标 | 极坐标图显示复数轨迹，Smith 圆图显示对角 S 参数的反射系数。点击轨迹可读取最近频点的复数值及归一化阻抗。 |
| 混合信号转换 | 按阈值将模拟信号转换为逻辑状态，或按每码增量将逻辑或总线转换为模拟阶梯波。 |

「工具 → 通道仿真」可建立单端 RC 通道。设置 PRBS7、PRBS15 或自定义位序列、速率和源端/接收端阻抗，依次添加封装与板级串联电阻、并联电容。点「运行」查看各级波形，或点「运行并看眼图」按该比特率折叠接收端响应。「查看网表」和「导出 SPICE」使用相同的电路与激励。

在「分析 → 通道仿真分析 → 双端口角点作业」中，可把当前通道转换为带参数的双端口电路，或导入含两个 `PORT` 的 SPICE 网表。运行集支持电阻、电感、电容、E/G 受控源和理想传输线。用「生成参数组合」设置各维取值，保存为 `.wvrun` 后可重新打开。每个完成的角点都可以查看复数 S 参数和导出 Touchstone。「原厂本机程序」和「原厂 SSH 程序」可调用所选环境中的 HSPICE 或 SPUTIL。导入双端口 `.spu` 可按原始频点转换参考阻抗。

## 脚本、回归与电路联动

- 「文件 → Tcl 脚本工作台」可访问已载入的波形。命令行也可以运行同一份脚本。以下命令从项目目录启动。

  ```sh
  "Waveform Studio.app/Contents/MacOS/launch" -ace_no_gui tests/reference/equations.tcl -ace_cmd_arg tests/reference/ramp.raw
  ```

- 「分析 → 方程与宏」每行输入一个公式，后续行可引用已生成的曲线。例如先输入 `delta = v(in)-v(out)`，再输入 `mean(delta)`。公式可以保存并在另一轮数据上重放。
- 「分析 → HSPICE 测量指令」接受 `.MEASURE` 卡，可在当前或多组结果上重放并导出结果。「分析 → 波形回归比较」对比两组结果。命令行 `-compare RULE [OUTPUT.csv]` 支持规则文件，添加 `--fail-on-diff` 可以通过退出码检测失败。
- 「文件 → 打开网表与探针」按 SPICE 网表层级追踪连接，可从节点绘制已载入的信号。双击元件可跳转到网表源行。「节点电流」按单点或区间平均查看支路电流。窗口内可打开无源 RC 网络分析或发起 Virtuoso 交叉探测。Virtuoso 需要在当前原理图会话中加载随应用提供的 SKILL 文件，并选择双方可访问的交换目录。
- 「分析 → PWL 激励编辑器」可以从源信号取点，输入 X/Y 或拖动点来修改波形，支持撤销、添加为新轨道和导出 SPICE 激励。
- 「分析 → 编辑并运行检查规则」可配置比较、上下界、包络、单调性和数字模式搜索，保存规则并定位首个违规坐标。
- 「分析 → 自动测量与波形计算」包含 ADC 指标、眼图与抖动统计和测量定义。可以保存定义并在重载数据后复算。多面板布局、监测器、独立纵轴和多参数扫描图通过「视图」或「分析」进入。

## 保存与导出

- **⌘S** 保存压缩的 `.wvs` 会话，内含原始样本、派生轨道、对比集合和主窗口视图状态。「文件 → 打开会话」恢复整个工作区。
- 「文件 → 保存当前视图为 WaveView SX」保存来源明确的轨道及其面板布局，支持相对路径。在两台机器之间使用时，同时保留 SX 引用的数据文件。用「打开会话」或命令行 `-x` 可恢复 `.sx`。
- 「文件 → 导出波形图」输出 PNG、JPEG、BMP、SVG 或 PostScript。
- 样本 CSV 保存每条信号的原始采样时刻和逻辑状态。多个信号无需共用同一时间网格。
- VCD 可导出时域模拟、数字和总线信号。具有时间单位的数据会量化到 1 fs。PWL 导出一个模拟信号，可作为 SPICE 电压源片段使用。

## 高级脚本和数学

Tcl 支持图窗、扫描、图形测量、眼图对象、用户函数和逐点回调。用 `-console` 打开交互工作台。文件菜单中的操作记录可保存为 Tcl，再用 `-tcl` 重放。Perl 提供独立进程接口，使用 `package CX`、`-ace_perl_no_gui` 或 `-ace_perl_gui`。可从项目目录执行以下样例。

```sh
cd tests/reference
"../../Waveform Studio.app/Contents/MacOS/launch" -ace_perl_no_gui perl_ace.pl
```

方程支持文件编号引用，如 `'0|v(out)'-'1|v(out)'`，以及多条扫描曲线、拟合、频谱与复数射频分析。选择波形后进入眼图测量窗口，可使用周期或外部时钟触发、拖动电平游标读取裕量。各函数的原版数值、独立验证及部分实现范围见[计算器验收表](tests/calculator_validation.tsv)。

## 验证

在项目目录运行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/bin/python3 -m unittest discover -s tests -v`。测试含独立数值回归、来源于 参考版本的 Tcl 输出和由 HSPICE 生成的参考测量结果。覆盖口径和交叉验证记录见 [兼容性记录](COMPATIBILITY.md)。

开发时还用公开的仿真输出验证了解析器。[SPICE RAW 样例](https://github.com/nunobrum/spicelib/tree/main/examples/testfiles)、[HSPICE 二进制样例](https://github.com/HMC-ACE/hspiceParser/tree/main/test)、[HSPICE ASCII 样例](https://github.com/raihanm90/HSpiceLab/tree/main/Examples)、[Spectre PSF ASCII 样例](https://github.com/KenKundert/psf_utils/tree/master/samples)。

经典二进制 PSF 的单轴 DC、AC 和瞬态样例已与对应的 ASCII 输出逐点比对。读取器使用随应用分发的 MIT 许可 psf-parser 0.2.1。[二进制及 ASCII 配对样例](https://github.com/ToonBettens/psf-parser/tree/main/tests/data)
