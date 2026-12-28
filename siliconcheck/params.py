"""siliconcheck.params -- 带证据分级的 HBM3 时序参数表。

四级证据，每一级都能被 audit 单独统计：

    JEDEC     值直接出自 JESD238 的某张表（必须写出表号）
    MODEL     出自第三方建模器/模拟器（如 Ramulator2），只说明"它这么用"
    GUESS     上游自己标了 "Guesstimate" 的推导值 —— 最危险的一级，
              因为它穿着公式的外衣，却没有标准的背书
    NONE      没有值

为什么必须分级：一份参数表里混着 JEDEC 表值和别人的猜测，而检查器只看数字，
最后输出的 PASS 看起来一样专业。分级让"这个 PASS 有多少是猜出来的"变成
一个必然被打印出来的数，而不是一段没人读的脚注。
"""
from collections import namedtuple

Param = namedtuple("Param", "name value tier src note")
TIERS = ("JEDEC", "MODEL", "GUESS", "NONE")

def _p(name, value, tier, src, note=""):
    return Param(name, value, tier, src, note)

def load_preset(name="HBM3_6400Mbps", org="HBM3_8Gb_8hi"):
    """返回 (params dict, org dict, [Param])。

    数值来源：Ramulator2 python/ramulator/dram/hbm3.py 的 HBM3.timing_presets
    与 HBM3.org_presets。上游把 JESD238 表号写在注释里，也自己标了几处
    "=== Ramulator Guesstimate ==="；本表按上游的标注如实分级，不替它抬高。
    """
    tck = 625                      # ps
    orgs = {
        # die Mb, channel Mb, stack, dq, sid, bg, bank
        "HBM3_16Gb_4hi":  dict(die=16384, chan=4096,  stack=4,  sid=1, bg=4, bank=4),
        "HBM3_8Gb_8hi":   dict(die=8192,  chan=4096,  stack=8,  sid=2, bg=4, bank=4),
        "HBM3_16Gb_8hi":  dict(die=16384, chan=8192,  stack=8,  sid=2, bg=4, bank=4),
        "HBM3_32Gb_8hi":  dict(die=32768, chan=16384, stack=8,  sid=2, bg=4, bank=4),
        "HBM3_32Gb_16hi": dict(die=32768, chan=32768, stack=16, sid=4, bg=4, bank=4),
    }
    o = orgs[org]
    R = "Ramulator2 hbm3.py"
    rows = [
        _p("tCK_ps", tck, "MODEL", R + " timing_presets/HBM3_6400Mbps", "与 rate=6400 的关系待核：625ps 对应 3200Mbps/pin，不是 6400"),
        _p("nBL",    2,   "MODEL", R, "HBM 的 CA 已经把 BL 算进命令周期"),
        _p("nCL",    20,  "GUESS", R, "上游整段标注 Guesstimate"),
        _p("nRCDRD", 31,  "GUESS", R, "上游整段标注 Guesstimate；读/写 RCD 分开是 HBM3 的特性"),
        _p("nRCDWR", 15,  "GUESS", R, "同上"),
        _p("nRP",    26,  "GUESS", R, "同上"),
        _p("nRAS",   45,  "GUESS", R, "同上"),
        _p("nWR",    33,  "GUESS", R, "同上"),
        _p("nRTP",   9,   "GUESS", R, "同上"),
        _p("nCWL",   10,  "GUESS", R, "同上"),
        _p("nRRDS",  4,   "GUESS", R, "同上"),
        _p("nRRDL",  5,   "GUESS", R, "同上"),
        _p("nFAW",   24,  "GUESS", R, "同上"),
        _p("nWTRS",  7,   "GUESS", R, "同上"),
        _p("nWTRL",  10,  "GUESS", R, "同上"),
        _p("nPPD",   2,   "GUESS", R, "HBM3 新增 tPPD，上游标注 Guesstimate"),
        _p("nCCDS",  2,   "MODEL", R, "未被计入 Guesstimate 段"),
    ]
    d = {r.name: r.value for r in rows}
    # ---- 派生项：公式写在这里，来源是上游的推导函数 ----
    import math
    derived = [
        _p("nRC",   d["nRAS"] + d["nRP"], "MODEL", R + " resolve_secondary_timings()", "= nRAS + nRP"),
        _p("nCCDL", max(4, math.ceil(2500 / tck)), "MODEL", R, "= max(4, ceil(2.5ns / tCK))"),
        _p("nCCDR", d["nCCDS"] if o["sid"] == 1 else 3, "GUESS", R,
           "sid==1 时等于 nCCDS；否则上游自己写 guesstimate 表 {2:3, 4:3}"),
        _p("nRTW", _nrtw(d["nCL"], d["nBL"], d["nCWL"], tck), "GUESS", R,
           "上游称出自 JESD238 Table 92/93 Note 18，但没有表值，只有这段算式"),
        _p("nRFC", _nrfc(o["die"], o["stack"], o["chan"], tck), "MODEL", R,
           "JESD238 Table 93 的 tRFC 表；32Gb 两行是上游 guesstimate"),
        _p("nREFI", 3_900_000 // tck, "MODEL", R, "JESD238 Table 93: tREFI <= 3.9us"),
        _p("nRREFD", max(3, math.ceil(8000 / tck)), "MODEL", R, "= max(3tCK, 8ns)"),
    ]
    rows += derived
    d = {r.name: r.value for r in rows if r.value is not None}
    # 内部检查器用 tXXX 命名（tRCD/tRP/...），参数表按上游用 nXXX，这里做一次映射。
    alias = {"nRCDRD": "tRCD", "nRCDWR": "tRCD", "nRP": "tRP", "nRAS": "tRAS",
             "nRC": "tRC", "nRRDS": "tRRD_S", "nRRDL": "tRRD_L", "nFAW": "tFAW",
             "nCCDS": "tCCD_S", "nCCDL": "tCCD_L", "nWTRL": "tWTR_L",
             "nRTW": "tRTW", "nRFC": "tRFC", "nREFI": "tREFI"}
    for src_name, dst in alias.items():
        if src_name in d and dst not in d:
            d[dst] = d[src_name]
    # 数值本身仍是周期；tCK 单独给出
    d["tCK_ns"] = tck * 1e-3
    return d, o, rows

def _nrtw(ncl, nbl, ncwl, tck):
    import math
    base = ncl + nbl - ncwl
    num = max(-2000, -2 * tck) + 5 * tck + 10 * (2500 + 20)
    return base + math.ceil(num / (10 * tck))

def _nrfc(die, stack, chan, tck):
    import math
    tbl = {(8192, 8, 4096): 260, (8192, 12, 6144): 310, (8192, 16, 8192): 350,
           (16384, 4, 4096): 260, (16384, 8, 8192): 350, (16384, 12, 12288): 410,
           (16384, 16, 16384): 450, (32768, 8, 16384): 450, (32768, 16, 32768): 550}
    ns = tbl.get((die, stack, chan))
    return None if ns is None else math.ceil(ns * 1000 / tck)

def tier_census(rows):
    out = {t: [] for t in TIERS}
    for r in rows:
        out[r.tier if r.value is not None else "NONE"].append(r.name)
    return out
