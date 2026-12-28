# silicon-compliance

[![ci](https://github.com/ZhangYangyi03/silicon-compliance/actions/workflows/ci.yml/badge.svg)](https://github.com/ZhangYangyi03/silicon-compliance/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.10%20%7C%203.12%20%7C%203.13-blue)
![licence](https://img.shields.io/badge/licence-MIT-green)
![deps](https://img.shields.io/badge/deps-none%20(stdlib%20only)-brightgreen)

一个项目，两个领域，同一套验收哲学。

    HBM3 命令流时序合规      siliconcheck/checker.py  trace.py  negatives.py  params.py
    光刻掩模可制造性检查      siliconcheck/gds.py      mask.py   maskneg.py   maskparams.py

    python -m siliconcheck.audit --domain all --gds <file.gds> --layer 68

选这两个领域不是因为它们看起来像一个，是因为它们缺的是同一件东西：
**一个在外人手里能复现的判据**。

## 为什么是这两个领域

HBM 国产化缺的不是又一个控制器 RTL，是**能被别人拿去验收控制器的东西**。
今天判断一个 HBM 控制器对不对，靠厂商 VIP（付费、闭源、绑仿真器）或者人眼读波形。
后果很具体：高校和小公司做 HBM 控制器研究没有可发表、可复现的合规判据；
越界的那条 JEDEC 时序规则从来没被任何免费工具检查过，问题只在硅片和良率里暴露。

光刻侧同样是缺判据，而且缺口更清楚：OpenILT（261★）和 LithoBench（153★）
把"版图像不像目标"做到了开源最好，没有一个说"这版版图能不能造"。
一个在 L2/EPE 上完美、在掩模规则上越界的优化结果，对晶圆厂是零，甚至负。

两个领域各有一个免费工具填这个空。它们共用同一套三道门。


## 怎么用（两条命令）

    # HBM3：直接吃仿真波形或模拟器 trace
    siliconcheck trace wave.vcd
    siliconcheck trace dram.trace --format simulator --cmd-map enc.json
    siliconcheck trace bench.csv --sarif out.sarif

    # 光刻：直接吃 GDS
    siliconcheck mask chip.gds --layer 68

    # 自检（CI 里就是这一条）
    siliconcheck selftest

退出码是判据：0 合规 / 1 有违规 / 2 读不了 / 3 规则没被负例覆盖。
把"读不了"和"有违规"分开，是因为这两件事的处理完全不同。

输入管线是 HBM 侧真正的入口，四条路进来同一个出口：

    VCD         Verilator / Icarus / Questa 都能写
    CSV         cycle,cmd,bank —— 手写激励两行就能喂
    ramulator2  "<cycle> <CMD> <addr>"
    DRAMsim3    "<cycle> READ <addr>"

VCD 那一条的边界必须说清楚：VCD 里没有"命令"这个概念，只有电压随时间的
变化。所以按名字找命令总线 + 按编码表解码，编码表不给就用 DFI 风格默认值。
解不出来认识的值会被计成 `undecoded_values` 并打印出来，**绝不静默丢弃**——
静默丢命令会让合规检查变成假 PASS，这是这个文件里最不能妥协的一条。

实测：同一份合法 trace 从 CSV / VCD / 模拟器文本三条路进来，解出的事件序列
逐条相同（tests/test_readers_three_formats_agree）。一份注入了 tRCD 违规的
VCD，只有 VCD 这条路能抓到它，且退出码为 1。

## 三道门

    positive   合规输入必须零违规                 ——有假阳性，检查器就没有信用
    negative   每条规则一个能恰好点亮它的反例      ——没被点亮的规则等于没验
    coverage   规则行使次数 + 每条规则最小余量     ——静态检查的盲区必须显式列出

第三道门是这类工具最常省略、也最该有的：一个检查器报 PASS，
你无法从 PASS 里知道它到底检查了什么。`rules_never` 和 `slack_min` 就是答案。

第四条门是这两个领域共有的、也是本仓库最想被记住的一点：**证据分级**。

    JEDEC   值直接出自 JESD238 某张表          0 项
    MODEL   出自第三方建模器，只说明"它这么用"   8 项
    GUESS   上游自己标了 Guesstimate 的推导值    16 项
    NONE    没有值                              0 项

一份参数表里混着标准表值和别人的猜测，而检查器只看数字，
最后那个 PASS 看起来一样专业。分级让"这个 PASS 有多少是猜出来的"
变成一个必然被打印出来的数，而不是一段没人读的脚注。

## 实测（本机，2026-12-28）

    HBM3
      正例   2800 条命令，24290 次规则检查，违规 0
      负例   12/12 条规则被自己的最小反例点亮
      覆盖   14 条规则全部被行使；最小余量 tFAW=1 周期，tRCD/tCCD/tRTW 均为 0
      分级   JEDEC 0 / MODEL 8 / GUESS 16 / NONE 0

    掩模（真实 sky130 GDS：agentic-eda/phys/adder8/adder8.gds，met1）
      正例   合成版图零违规
      负例   4/4 条规则被最小反例点亮
      实跑   610 个图形 -> 2.1 秒，156 条宽度违规、44 条间距违规、294 条面积违规
      一条真违规：(100nm x 85nm) 的矩形，met1 最小宽度 140nm

    解析器验证：40nm 宽的矩形量出来 39.99nm，8nm 的量出 8.00nm。
    栅格只用于定位最窄处，宽度用精确点到边界距离确认。

## 它诚实地说了什么（不做的事）

HBM3
  * 只检查 14 条时序规则的白名单，不是协议全集。刷新调度、地址映射、
    ZQ 校准、伪通道隔离、DFE 训练都不在里面。
  * 不替代厂商 VIP 或形式验证。它跑在命令流上，命令流从哪来是调用方的事
    （RTL 仿真 trace、模型 dump、手写激励都行）。
  * 不做性能评估。合规和带宽是两件事。
  * 参数表默认**不填 JEDEC 值**：把 RAMULATOR2 的 GUESS 当真值来用，
    比不检查更危险，因为 PASS 看起来一样。

掩模
  * 只检查四条几何规则：最小宽度、最小间距、最小凹口、最小面积。
    不含 OPC 后验证、EPE、PVBand、光刻胶剖面、多重曝光分解。
  * 间距按**连通块**算，不按网表。GDS 里没有连通性信息，所以一条网络的
    内部接缝靠"接触/重叠就并块"近似。这是近似，不是判据。
  * 对 TEXT / BOX 的语义和 PATHTYPE 1/2 的端帽只做简化处理。
  * 性能界：610 个图形 2.1 秒，两两比 + bbox 预筛。图形上到十万级要换 R 树，
    目前规模不需要。

## 三个踩过的坑（写下来，因为它们是同类工具的死法）

1. **变换必须真的作用到坐标上。** 第一版 flatten 算了 MAG/ANGLE/reflect 矩阵
   却没应用，所有阵列引用叠在原点，间距检查凭空多出两万四千条"违规"。
   几何检查器的第一个假阳性来自变换，不是规则。
2. **凸多边形没有凹口。** 一个矩形自己会报"凹口 = 短边"，把宽度的事重报一遍，
   而且把 min_width 的负例污染成双重违规。凹口是两个相对边之间的事。
3. **最小宽度必须留在图形内部求。** 只比较"到边界的距离"不做内含检查，
   坐标下降会一路走出图形，半径变成几千 nm —— 这是朝合规方向错的，
   是掩模检查里最贵的那种错，因为没人会怀疑一个 PASS。

## 结构

    siliconcheck/params.py       HBM3 参数表，四级证据 + 上游出处
    siliconcheck/checker.py      HBM3 流式时序检查器，13 条规则
    siliconcheck/trace.py        合法命令流生成器（按最早可发时刻前瞻）
    siliconcheck/negatives.py    每条 HBM3 规则一个最小反例
    siliconcheck/gds.py          只读 GDSII 解析 + 层次展开（变换真的应用）
    siliconcheck/mask.py         掩模四条规则 + 栅格定位/精确确认
    siliconcheck/maskneg.py      每条掩模规则一个最小反例
    siliconcheck/maskparams.py   掩模规则表，--strip-rules 强制外部提供规则书
    siliconcheck/readers.py      VCD / CSV / ramulator2 / DRAMsim3 -> 命令流
    siliconcheck/cli.py          siliconcheck trace|mask|selftest，退出码当门
    siliconcheck/sarif.py        违规 -> SARIF 2.1.0，可直接进 GitHub code scanning
    siliconcheck/audit.py        两个领域 + 跨领域证据分级（给人看的报告）

纯标准库，无依赖。CI 只要一个 python。

## 下一步（按顺序）

1. HBM3：把 params.py 里 16 项 GUESS 换成 JESD238 具体表页的值。
   这一步只能人做，无从猜；`tier_census` 会一直显示还剩几项。
2. HBM3：命令流适配器 —— Verilator/Questa 的 VCD、ramulator2 的 trace dump。
3. 掩模：从 GDS 接管晶圆厂自己的 rule deck（.lydrc / runset 格式），
   而不是把 sky130 的数值当默认。
4. 掩模：反向输出 —— 不只说"哪条违规"，而是"把这块改宽 12nm 就合规"，
   这是版图工程师真正要的东西。
5. 已完成：SARIF 输出（--sarif），可直接进 GitHub code scanning。

## 许可

MIT。
