# 波形与诊断格式验证

原版基线为 参考环境的 Synopsys Custom WaveView S-2021.09。格式名称参考该版本 User Guide 的 Supported File Formats。独立读取使用应用的本地解析器或本地依赖。厂商后端须由用户显式选择可用工具或已授权的 SSH 主机。

## 独立读取

| 格式 | 验证输入 | 验证范围 |
| --- | --- | --- |
| SPICE3 / ngspice / LTspice RAW | ngspice 实际生成的 ASCII/二进制及 LTspice 样例 | 瞬态、DC、复数 AC 分量、可识别的步进 |
| HSPICE POST | 参考环境 PrimeSim 自建电路实际输出及公开样例 | 9601、2001 的 ASCII/二进制，2013 混合精度二进制，瞬态、DC、AC、扫参、Monte Carlo |
| HSPICE 测量与统计 | 参考环境 实际 .mt0、.mc0、.ava.annotate、.ic0，另有自建 .ma/.ms 单测 | 测量、运行序号、局部变差贡献、保存的节点电压。Monte Carlo 波形与测量误差小于 1e-7 |
| HSPICE RF 与 .PRINT | 参考环境 实际 HB、周期噪声、.printpn、.lis。ngspice 实际打印表 | 已验证的幅相、实虚部、周期噪声和文本列变体 |
| HSPICE W-element | 参考环境 实际 PRINTZO 输出。自建传统 .rlgc 经原厂接受，并与等价内联模型产生相同 WZO | .wzo 对称复阻抗下三角。传统 .rlgc 六组静态系数 |
| Cadence WSF ASCII | 参考环境 HSPICE CDS=2 真实生成 .tr0/.sw0/.ac0 | WSF 2.00 单轴实数记录，AC 按文件中的标量读取 |
| Cadence Spectre PSF | 参考环境 Spectre 实际 ASCII 与二进制产物及公开样例 | 单轴瞬态、DC、复数 AC、已验证的窗式二进制布局。二进制使用随包 MIT 依赖 |
| Spectre OP | 参考环境 Spectre 21.1 实际 .info 与无扫描 .dc | 结构化设备属性、单位、单点节点值 |
| Cadence ADE / OCEAN runObjFile、Spectre logFile | 参考环境 Cadence OCEAN 实际生成三角点索引，索引路径填入实际 Spectre 仿真波形 | rr 参数 500/1000/2000 与原版 ACE 一致，末点 2/3、1/2、1/3 V。双轴嵌套用自建单测覆盖 |
| CSDF、PSpice 文本 | 参考环境 HSPICE 实际 CSDF，按发布格式自建 PSpice 文本及十六进制索引测试 | 已验证的实数波形与文本索引，PSpice 专有二进制另列 |
| Verilog VCD | 仿真或转换生成的 VCD，另有自建回归样本 | 时标、层级、模拟、数字、总线。大文件紧凑状态向量 |
| FST、GHW | 实际仿真产物和公开样例 | 本机 PyWellen 能解码的类型，部分多维阵列受上游限制 |
| Vivado WDB | AMD Vivado 2025.2 真 WDB | 本地 wdbcvt 解码，仅指 Vivado 家族 |
| WaveView 表 / 旧 OUT / CSV | 参考环境 WaveView 实际输出，另有自建导入及回环案例 | 实数、支持的复数表及二维表、数字、总线、本应用重开 |
| HSIM 数字向量、HSIM 风格测量 .mt | 参考环境 HSIMplus 实际发布的 RAM 输入与输出 .vec，分别 20 路和 8 路。PrimeSim MEASFORM=2 原厂生成的键值测量 | 逻辑输入与期望值、组合十六进制、x/z、相对时间和周期。测量读回两个 ALTER 的 0.5 V 和 0.6667 V，独立 HSIM 变体尚待样本 |
| SPICE PWL、选列文本、gzip | 自建原版格式示例，PWL 的样本另外逐点核对 参考环境 HSPICE | 字面量 V/I PWL、无标题数据、列映射、gzip |
| Touchstone 1.x/2.0、CITIfile | 公开样例和自建矩阵/参数回归 | 单端网络、已验证的上下三角、噪声、CITI 多维。Touchstone 混合模式未覆盖 |
| Tektronix WFM | Tektronix 官方代码库真实样例 | 模拟 50,000 点、数字 2,500 点、100 × 2,500 FastFrame、标记 I/Q 3,625 点。其它存储模式有待验证 |
| Keysight Infiniium BIN | 自建规范相符的二进制，逐点对照 Keysight 官方脚本 | 模拟峰值上下包络、数字缓存、分段时标。未使用实体 Keysight 仪器捕获样本 |
| LeCroy TRC | 公开实际捕获文件，普通 502/100,002 点、序列 20 × 502 点 | LECROY_2_3 的字节/字、分段触发偏移。RIS、双数组和超 2 GB 扩展待验证 |
| IBIS 模型 | TI 正式发布的 SN74LVC1G04 Rev. C | 可读 28 组 I/V、钳位或 V/T，共 84 条 typ/min/max 曲线。保留负载条件及缺失角点 |
| Liberty 时序库 | IHP Open PDK SG13G2 标准单元的真实 TT 1.20 V / 25 °C 库 | 载入 90 个单元与横轴单位组合，展开一维或二维 NLDM 时序和约束。保留输入输出弧、条件、轴和 SI 单位 |
| CustomSim / NanoSim .err* | 按文档自建的计时报告 | 读取事件、信号和时刻。压缩或二进制 .errz 未取得真实文件 |
| SPICELint / Spectre / HSPICE 诊断 | 原版实际九规则 Lint 报告，参考环境 真实 Spectre SFE-23 和 HSPICE 错误行 | 规则、严重度、来源行号和对象，GUI 呈现、选项、CSV 与网表跳转 |
| HSIMplus CircuitCheck SOA | 已安装 HSIMplus 教程的实际历史报告，19 个违规时窗、两个约束 | 保留时窗、峰值、波形游标定位与 CSV。未取得其它 CircuitCheck 变体 |
| MAT、会话及 WaveView SX | MAT 本地回环及原版 SX 交换样例 | 已验证的 MAT 数组及兼容 SX 视图布局 |

## 原厂后端

| 格式或工作流 | 实际验证 |
| --- | --- |
| FSDB | 真实 FSDB 通过 Verdi fsdb2vcd 转换。vcd2fsdb 写出再读回的模拟、数字和总线样本均有验证 |
| VPD | 实际 VCS VPD 通过厂商 vpd2vcd 读取 |
| WDF | 真实 WDF 模拟、复数 AC、数字及总线可读。原厂写入和 -c/-r/-ri/-rv 均生成可重开的 WDF 3.01 |
| Spectre PSFXL | 参考环境 实际 Spectre 主文件、波形、信号索引、logFile，经 OCEAN 读回两路真实瞬态 |
| 通用 WaveView ACE 转换 | 已验证 VCD、WDF。未取得相应格式样本的家族不计入验证 |
| 原厂 SPICELint | 实际调用原厂批处理并解析新的九规则报告。远程独立网表由用户显式选择 |

## 待真实样本或独立实现

- StarSim wdb/wv/xp、HSIM/NanoSim/CustomSim 专有 WDB、ELDO/ADMS COU/WDB、AdiT TR0/TB0。Vivado WDB 使用另外的格式。
- Saber AI/PL、ModelSim WLF、ADS .ds、PSpice 二进制 DAT、Allegro SIM、SAE resultsMap.xml/results.xml、Maestro 私有历史库。参考环境的 Mentor 安装树里只有 Calibre，未找到 ModelSim 转换器。
- HSPICE NW/XP、传统 .mct0 专用变体、频变 RLGC 表和字段求解器输出、WSF 二进制。Synopsys 说明 2011.09 起由 .mc# 汇总原来 .mct# 等文件中的随机变量，已验证当前 .mc0。
- SDIF、MICS、TI-punch、IBIS AMI/模型仿真、Liberty 高阶时序及 CCS/LVF 模型、示波器的其他捕获布局。
- 二进制或压缩 .errz，以及未取得样本的 CircuitCheck 变体。HSIMplus 当前安装的重跑没有产出新 SOA 报告。

## Cadence 原理图交换

在 参考环境的 Cadence Virtuoso IC618 中创建独立的 OpenAccess 测试单元并运行随包 SKILL 脚本。测试请求在匹配的原理图中选中一条实际导线，并将同一网名原样写回 .wvp。交换通过文件完成，使用者在 Virtuoso 中加载并调用脚本。

参考 [Tektronix 测试文件](https://github.com/tektronix/tm_data_types/tree/main/tests/waveforms)、[Keysight BIN 规范与官方转换示例](https://helpfiles.keysight.com/csg/d9300a/Help/Infiniium-UG/Content/Topics/Files/BIN_File_Format.htm)、[Teledyne LeCroy MAUI 手册](https://cdn.teledynelecroy.com/files/manuals/maui-remote-control-and-automation-manual.pdf)、[LeCroy 实测文件](https://github.com/lobis/lecroy-scope/tree/main/tests/files)、[Synopsys HSPICE Signal Integrity Guide](https://ece.iisc.ac.in/~dipanjan/E8_262/hspice_si.pdf)、[TI 的 SN74LVC1G04 模型](https://www.ti.com/product/SN74LVC1G04)和 [IHP SG13G2 Liberty](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/main/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib)。

### ADE result summary and lifetime corners

The Analysis menu opens a result table for the active sweep family or a scalar
measurement table. It supports the last point, interpolation at a specified
coordinate, extrema and sample mean, plus inclusive limits and a selectable
baseline. A percentage change needs a nonzero baseline. CSV exports retain the
signal, operation, bounds and baseline with every row. The lifetime workflow uses
age parameters already present in simulation results.

- Actual Cadence OCEAN `paramRun` manifest and three Spectre PSF transient runs
  opened in the local Tk dialog. At `rr=500/1000/2000`, output was
  `0.6666666667/0.5/0.3333333333 V`. A 0.34 V lower limit failed only the last
  corner.
- The File menu's resistor lifetime example uses the bundled simulator-produced
  `aging_divider.tr0`. Reproduce it from `tests/fixtures/aging_divider.sp` with
  `hspice -i aging_divider.sp -o aging_divider`. HSPICE S-2021.09-SP1
  produced `0.5/0.4950495064/0.4761904776 V` for the authored resistor model
  at `age=0/1/5` years. The five-year result is 4.7619% below the zero-year
  baseline. `tests/test_ade_results.py` exercises the bundled binary file,
  the Tk table with a 0.49 V limit, the exported CSV, and missing scalar values.

### VCS logic playback into HSPICE

Open `tests/fixtures/mixed_bridge.vcd` and choose **文件 → 数字波形转 SPICE 激励…**.
Export `digital_drive.inc` for `toggle.drive`, with 0/1 V levels, a 10 ps edge
and target node `in`. The authored SPICE netlist in `tests/fixtures/mixed_bridge.sp`
includes this source. Open the resulting HSPICE `.tr0` to inspect `v(in)` and
`v(out)`. The existing analog threshold conversion can measure their logic
transitions. The file handoff is sequential and unidirectional.

The VCD was produced by Synopsys VCS S-2021.09-SP1 with
`vcs -full64 mixed_bridge.v -o simv` and `./simv`. HSPICE S-2021.09-SP1
produced the bundled `mixed_bridge.tr0` from the actual generated include and
`hspice -i mixed_bridge.sp -o mixed_bridge`. Run these commands in a scratch
directory with the respective licensed tools. The input changes at 1 and 4 ns.
A 1 kΩ/1 pF circuit response crosses 0.5 V at approximately 1.698 and 4.647 ns.
`tests/test_mixed_bridge.py` checks both generated waveforms, analog threshold
conversion, actual Tk export, and unsupported digital states.

Design bindings were verified on stock WaveView S-2021.09 with the authored
SPICE netlist and its HSPICE results. `sx_bind_waveform` returned a file handle
when it opened a new waveform and an empty value for an already loaded handle.
Locally, `sx_design_signal` uses the bound file even when another waveform file
is active. The netlist window also supports an explicit per-dataset signal-to-net
binding, with a Tk regression covering both probe directions and clearing a
manual alias. These manual aliases are kept while the netlist window is open.

### Cadence real-time AMS reference

The Cadence example is an external simulator run followed by waveform import.
In a scratch directory containing `tests/fixtures/mixed_ams.vams` and
`tests/fixtures/mixed_ams.scs`, run:

```sh
xrun -64bit -ams -disable_ams_flex -analogcontrol mixed_ams.scs mixed_ams.vams -top ams_bridge
psf -i mixed_ams.raw/tran.tran.tran -o mixed_ams.psf
```

On 参考环境, Xcelium 20.09-s001 ran the Verilog-AMS testbench with Spectre
19.1.0.396.isr8. Spectre completed with zero errors and one warning about
an unattached ground node. The simulator logged the 0.5 V rising crossing at
1.005 ns. Importing the vendor-converted ASCII PSF gives 407 samples of the
electrical node, with interpolated edges at 1.004998 ns and 4.004996 ns.
`tests/test_mixed_bridge.py` checks the captured file and both crossings.
The native binary PSF layout 768 opens directly for this one-axis,
singleton-group scalar-double data. The regression compares those values with
Cadence's ASCII conversion. A native synchronized Synopsys VCS/HSIM run
was also attempted using the installed tutorial. VCS reached the AMS loader,
which failed while selecting the analog simulator with `ccfParserExe`.
