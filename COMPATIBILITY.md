# WaveView 兼容性记录

对照版本为 参考环境中的 Synopsys Custom WaveView ADV S-2021.09。桌面应用名为 Waveform Studio 0.5。复核时使用自行编写的输入、脚本和电路，分别运行本机程序和所列参考工具。原版手册、二进制文件和许可证没有随应用分发。

Windows x64 发行包提供 Tcl ACE 批处理和桌面脚本。Perl ACE 使用系统 Perl 及 Unix 文件描述符传递，已在 macOS 和 Linux 验证。Linux 的厂商后端需要自行提供相应的转换器和许可。平台专有系统打印功能以各端发行说明为准。

## 进度口径

本记录同时核对 S-2021.09 的脚本、计算器、格式和实际操作流程。覆盖百分比随所问范围而变。用户可以在清单中定位到具体名称、样例及已知差异。厂商后端需要显式配置。本机应用在未配置后端时仍可启动并运行已实现的独立功能。

- [桌面与工具流程清单](tests/workflow_inventory.tsv)按原版手册的使用任务列出完整、部分及缺失项。验收说明中记录了常用操作的实际入口。
- [计算器清单](tests/calculator_validation.tsv)逐名区分原版数值对照、独立数学校验以及有重要参数差异的实现。
- [原版格式盘点](tests/format_inventory.tsv)拆分手册列出的 21 组、57 项原子格式。详细变体、真实文件、可选读取器与验证条件见[格式验证记录](FORMAT_VALIDATION.md)。
- [ACE 执行记录](tests/ace_validation.tsv)列出测试经正常接口成功调用过的命令和证据。运行 `python3 tests/ace_validation.py` 可重做观察。数值、符号、交互状态和图像内容另外由对应的测试断言核查。

| 功能范围 | 可复核的能力 | 全量兼容仍需覆盖的部分 |
| --- | --- | --- |
| 文件与数据集 | 多文件、多分析、层级搜索、拖入绘图、单击直接绘图、通配符、最近文件、重载源文件 | 读写中的部分文件格式和复杂扫描重载与绑定 |
| 本机格式读取 | ASCII 和二进制 SPICE RAW、HSPICE POST、HSPICE .MEASURE/.PRINT 表、HB/PN、经典 PSF、CSDF、部分 PSpice 输出、CITIfile、Touchstone 1.x/2.x 与噪声数据、VCD、CSV、WaveView 表格、MAT v4、实数和复数文本表及 SPICE PWL | 同一扩展名的变体应逐一验证。HSIM/XA/NanoSim WDB、旧 NW 和 ModelSim WLF 缺有效读回验证 |
| 可选格式工具 | 本机 PyWellen 读取 FST/GHW，wdbcvt 读取 Vivado WDB。参考环境的 Verdi 读取 FSDB，VCS 读取 VPD，OCEAN 读取 PSFXL 标量瞬态，WaveView 读取 WDF 瞬态、AC 和数字总线 | Vivado WDB 和 Synopsys WDB 是不同格式。PSFXL 完整家族与复杂 GHW 类型仍需覆盖 |
| 绘图和工作区 | 独立/叠加绘图、命名面板、跨文件比较、共享游标、横轴缩放和撤销重做、纵轴刻度、独立数据表、游标定位、总线助记符、绘图标注 | 更细的停靠布局、每种渲染模式和全部个性化设置 |
| 会话和输出 | 自包含 WVS，源文件引用型 SX，CSV/VCD/PWL/MAT 和当前主图 SVG/PNG/JPEG/BMP/PS | SX 外部触发眼的源引用、厂商方程源及部分测量标注 |
| 光标与测量 | 采样吸附、A/B、纵横向标记、区间均值/RMS/积分、延迟、边沿、频率、占空比、抖动、过冲、稳定时间 | 覆盖原版所有触发选项、统计策略、DDR 规范降额和 RF 专项测量 |
| 域转换与图表 | FFT/DFT 频谱、眼图与多边形眼罩检查、通用源同步 DDR setup/hold、直方图、XY、Pareto、Q-Q、相关矩阵、Smith 和极坐标，2D/3D 参数扫描与等值线 | 所有眼罩/协议、谐波和跨扫描分析选项 |
| 方程与信号处理 | 命名波形、跨网格插值、数学运算、标量测量、宏文件、重放测量，A/D、D/A、位拼接/提取、缩减采样 | 部分谐波、眼图函数、原版可选参数及厂商宏文件布局 |
| 回归与自动化 | Tcl GUI 和批处理使用真实 Tcl 解释器，支持一部分 sx_* 命令和 -compare 规则；包括来源文件、查找、扫描、属性、脚本创建信号和样本导出 | S-2021.09 实例列出 367 个 sx_* 名称。同名命令还应验证参数、精度、窗口状态、错误及资源释放。Perl 各命令返回类型、完整回归报告协议和窗口状态仍需扩大验证 |
| 电路调试与集成 | 分层 SPICE 网表、源代码行定位、节点双向定位、单点/区间支路电流、被动 RC 网络求解；真实 Virtuoso 原理图通过文件/SKILL 桥双向探测 | 完整 DesignView/ConnectionView、其他原理图平台、ADE/Custom Designer 全流程 |
| 专项工具和设置 | PWL 编辑器（插点、拖动、撤销、导出），ADC 静态和动态分析，HSPICE 测量卡重放，源数据重新载入后复算、自定义快捷键、可编辑并导出 HSPICE 网表的单端 RC 通道和 PRBS 激励 | 更多 CircuitCheck 报告族、多端口/IBIS-AMI 通道、商业联动协议及所有设置文件 |
| 容量与性能 | 二进制 RAW 按需映射、VCD 紧凑存储、大会话分列流式存储、按屏幕像素绘图 | 大型企业工程上的响应、内存峰值，以及所有布局的持续压力测试 |

## 接口名称盘点

计数基线为 参考环境 运行时发现的 367 个 ACE 命令名、手册第 7 章列出的 206 个计算器函数名。在项目目录运行 `/opt/homebrew/bin/python3 tests/coverage_inventory.py` 列出当前版本注册的接口，运行时成功调用过的命令可进一步在执行记录中查验。53 个图形测量相关命令包含创建、删除及绘制随参数或坐标的变化。Perl 通过本地子进程使用相同的已实现命令。在该 参考环境 安装上，原版 Perl 模式启动了 Perl，但测试调用未加载 CX 的函数绑定，本机 Perl 模式另用真实 Perl 程序验证。

## 参考对照

- 同一份自编 Tcl 脚本分别在 参考版本和本机运行。斜坡波形 27 项、扫描 16 项、方程 21 项的输出可直接比较。涉及加减运算、按句柄引用、带名称的派生信号、正弦、比较、积分和从两端搜索交点。[脚本与期望值](tests/reference/)
- 另有 40 项计算器检查，含方差、加权均值、积分波形、导数、翻转/平移坐标、重采样和复数分量。使用非等间隔波形另验样本平均与时域加权平均的差异。
- 原版写出的双面板 SX（drive、response）在本机读回。将本机写出的 SX 和相对路径 RAW 交给原版 GUI，原版读回两个面板、v(in)、v(out)，首面板横轴为 0.5–2.5 ns。测量标注等未应用的设置会在本机提示。[回归用例](tests/test_sx_session.py)
- 原版 -compare 与本机在 4 个采样点上比较两条波形，均在 v(out) 的 2 ns 处发现差异。原版 0.05 V 容差下检出 0.4 V 差值。[回归用例](tests/test_wave_checks.py)
- HSPICE 在 参考环境 上运行项目中自编的测量电路。使用实际 .tr0 重放测量，并与 .mt0 比较。涵盖触发/目标延时、FIND、WHEN、极值、平均、RMS、积分与 PARAM 结果。[测量用例](tests/test_hspice_measure.py)
- RC 网络求解使用分层 R/C、已知偏置和频率。经实际 HSPICE 对照，等效电阻为 1500 Ω，等效电容为 4.5 pF。复数交流输入电流也按实部和虚部检查。[RC 对照](tests/test_design_rc.py)
- 用 参考环境的 HSPICE 在两电阻一电容电路的 1.5 ns 处测量三支路电流。读回实际保存的采样并按节点方向相加，残差低于 1 nA。缺少直接电流时，R 按端电压差求电流，C 的瞬时读数取已保存电压的分段斜率。[原生电流用例](tests/test_current_debug.py)
- 同一份 75 Ω 双端口数据的 50 个射频表达式在 参考环境 与本机逐点对照，包含端口参数转换、VSWR、稳定性因子和增益。方程清单将 RF 分类下的每个操作名计一次。[射频对照](tests/test_formula_rf.py)
- 将本机单端通道的三段加载 RC 网络和位序列直接导出给 参考环境 HSPICE。六个接收端电压相差至多 7 µV。同一桌面流程支持设置、运行、网表预览和接收端眼图。[网表与回归](tests/test_channel_sim.py)
- 用原版打开本机写出的线性/对数轴、直方图、眼图、独立 X 变量图。后者支持不同数据文件中未显示的信号作为横轴。[操作与对照](tests/test_typed_panels.py)
- 大型 RAW 的可重跑基准覆盖 100 万点、16 条模拟信号。不同机器和磁盘缓存会影响结果。[性能脚本](tests/benchmark_raw.py)

Synopsys 的公开产品说明概括了多格式输入、信号处理、测量与 EDA 集成范围。[Synopsys Custom WaveView 产品说明](https://www.synopsys.com/content/dam/synopsys/verification/datasheets/Custom-WaveView-ds.pdf)
