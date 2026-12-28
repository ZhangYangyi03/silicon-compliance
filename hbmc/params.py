"""hbmc.params -- 时序参数表：每个数值都必须带出处，无出处就不许进检查器。

MODEL: 这里挂的是"结构"，不是"事实"。src=None 的项在 strict 模式下无法运行，
这是故意的：一份不知道数值出自哪一版 JESD238 哪张表的检查器，
比没有检查器更危险，因为它会给出一个看起来很专业的 PASS。
"""
from collections import namedtuple

Param = namedtuple("Param", "name unit value src note")

def table(**override):
    """返回 (dict name->value_cycles, list Param)。override 用于速度等级切换。"""
    rows = [
        Param("tCK",   "ns",    None, None, "时钟周期；HBM3 8Gbps/pin 时 = 0.125ns，由速度等级决定"),
        Param("tRCD",  "cycles", None, None, "ACT->RD/WR"),
        Param("tRP",   "cycles", None, None, "PRE->ACT"),
        Param("tRAS",  "cycles", None, None, "ACT->PRE 最小"),
        Param("tRC",   "cycles", None, None, "同 bank ACT->ACT 最小 (= tRAS+tRP)"),
        Param("tRRD_S","cycles", None, None, "异 bank group 相邻 ACT"),
        Param("tRRD_L","cycles", None, None, "同 bank group 相邻 ACT"),
        Param("tFAW",  "cycles", None, None, "四激活窗口"),
        Param("tCCD_S","cycles", None, None, "异 bank group 相邻列命令"),
        Param("tCCD_L","cycles", None, None, "同 bank group 相邻列命令"),
        Param("tWTR_L","cycles", None, None, "WR->RD 同组"),
        Param("tRTW",  "cycles", None, None, "RD->WR"),
        Param("tRFC",  "cycles", None, None, "REF 占用时间"),
        Param("tREFI", "cycles", None, None, "REF 间隔上限"),
    ]
    val = {}
    for r in rows:
        if r.name in override:
            val[r.name] = override[r.name]
        elif r.value is not None:
            val[r.name] = r.value
    return val, rows

def missing(rows, val):
    return [r.name for r in rows if r.name not in val]
