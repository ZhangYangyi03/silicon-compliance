"""siliconcheck.negatives -- 每条规则一个最小反例，不多不少只违反一条。

为什么不用"在合法流上变异"：把一条命令往时间轴前移，往往先破坏了时间有序性，
或者干脆把命令挪到它依赖的 ACT 之前——那测的是另一条规则。
最小反例没有这个问题：三条命令，一条规则，期望违规数恰好为 1。
"""
from .checker import Checker

def cases(p):
    """返回 [(rule, [(cycle, cmd, bank), ...])]。bank 布局 4 IB x 4 bank。"""
    G = 4
    return [
        ("tRCD",   [(0, "ACT", 0), (p["tRCD"] - 1, "RD", 0)]),
        ("tRAS",   [(0, "ACT", 0), (p["tRAS"] - 1, "PRE", 0)]),
        ("tRP",    [(0, "ACT", 0), (p["tRAS"], "PRE", 0),
                    (p["tRAS"] + p["tRP"] - 1, "ACT", 0)]),
        ("tRC",    [(0, "ACT", 0), (p["tRAS"], "PRE", 0),
                    (p["tRC"] - 1, "ACT", 0)]),
        ("tRRD_S", [(0, "ACT", 0), (p["tRRD_S"] - 1, "ACT", G)]),
        ("tRRD_L", [(0, "ACT", 0), (p["tRRD_L"] - 1, "ACT", 1)]),
        ("tFAW",   [(0, "ACT", 0), (p["tRRD_S"], "ACT", G),
                    (2 * p["tRRD_S"], "ACT", 2 * G), (3 * p["tRRD_S"], "ACT", 3 * G),
                    (p["tFAW"] - 1, "ACT", 1)]),
        ("tCCD_S", [(0, "ACT", 0), (0, "ACT", G), (p["tRCD"], "RD", 0),
                    (p["tRCD"] + p["tCCD_S"] - 1, "RD", G)]),
        ("tCCD_L", [(0, "ACT", 0), (p["tRRD_L"], "ACT", 1),
                    (p["tRCD"], "RD", 0),
                    (p["tRCD"] + p["tCCD_L"] - 1, "RD", 1)]),
        ("tWTR_L", [(0, "ACT", 0), (p["tRRD_L"], "ACT", 1), (p["tRCD"], "WR", 0),
                    (p["tRCD"] + p["tWTR_L"] - 1, "RD", 1)]),
        ("tRTW",   [(0, "ACT", 0), (p["tRCD"], "RD", 0),
                    (p["tRCD"] + p["tRTW"] - 1, "WR", 0)]),
        ("tRFC",   [(0, "REF", 0), (p["tRFC"] - 1, "REF", 0)]),
    ]

def run(p, verbose=True):
    out = []
    for rule, stream in cases(p):
        ck = Checker(p)
        for c, cmd, bank in sorted(stream):
            ck.feed(c, cmd, bank)
        rep = ck.report()
        hit = rep["by_rule"].get(rule, 0)
        extras = {k: v for k, v in rep["by_rule"].items() if k != rule}
        out.append((rule, hit, extras))
        if verbose:
            print("  %-9s 目标规则命中 %d  附带 %s" % (rule, hit, extras or "-"))
    return out
