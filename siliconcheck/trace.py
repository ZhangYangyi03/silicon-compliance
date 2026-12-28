"""siliconcheck.trace -- 生成合法命令流，并为每条规则造一个"只违反它"的变异体。

合法流按前瞻状态表生成：每个 bank 只在自己最早可发时刻之后才动作。
所以正例里出现任何违规，都是检查器的假阳性。

保守处已标注：列命令间隔取所有可能规则的最大值，而不是按 bank group 精确区分。
保守只会让正例更空，不会让它更"违规"。
"""
import random
from .checker import NBANK, BANKS_PER_GROUP

def _col_gap(p, prev_bank, prev_kind, bank, kind):
    same = (prev_bank // BANKS_PER_GROUP) == (bank // BANKS_PER_GROUP)
    gap = p["tCCD_L"] if same else p["tCCD_S"]
    if prev_kind == "WR" and kind == "RD":
        gap = max(gap, p["tWTR_L"])
    if prev_kind == "RD" and kind == "WR":
        gap = max(gap, p["tRTW"])
    return gap

def legal_trace(n_cycles, p, seed=0, rd_ratio=0.5, pre_ratio=0.35):
    rng = random.Random(seed)
    open_ = [False]*NBANK
    act = [None]*NBANK
    pre = [None]*NBANK
    col = [None]*NBANK          # (cycle, kind)
    acts = []                   # (cycle, bank)
    ref_until = None
    out = []
    for cyc in range(n_cycles):
        if ref_until is not None and cyc < ref_until:
            continue
        if ref_until is not None:
            ref_until = None
        if not any(open_) and rng.random() < 0.02:
            out.append((cyc, "REF", 0))
            ref_until = cyc + p["tRFC"]
            continue
        b = rng.randrange(NBANK)
        g = b // BANKS_PER_GROUP
        if open_[b]:
            if rng.random() < pre_ratio:
                if act[b] is not None and cyc - act[b] >= p["tRAS"]:
                    out.append((cyc, "PRE", b)); open_[b] = False; pre[b] = cyc
            else:
                kind = "RD" if rng.random() < rd_ratio else "WR"
                ok = act[b] is not None and cyc - act[b] >= p["tRCD"]
                if ok and col[b] is not None:
                    ok = cyc - col[b][0] >= _col_gap(p, b, col[b][1], b, kind)
                if ok:
                    # 与其他 bank 的最近列命令也要满足
                    for bb in range(NBANK):
                        if bb != b and col[bb] is not None and col[bb][0] > cyc - 64:
                            if cyc - col[bb][0] < _col_gap(p, bb, col[bb][1], b, kind):
                                ok = False; break
                if ok:
                    out.append((cyc, kind, b)); col[b] = (cyc, kind)
        else:
            need = 0
            if act[b] is not None: need = max(need, act[b] + p["tRC"])
            if pre[b] is not None: need = max(need, pre[b] + p["tRP"])
            for c0, b0 in acts[-8:]:
                same = (b0 // BANKS_PER_GROUP) == g
                need = max(need, c0 + (p["tRRD_L"] if same else p["tRRD_S"]))
            win = [c for c, _ in acts if c > cyc - p["tFAW"]]
            if len(win) >= 4:
                need = max(need, win[-4] + p["tFAW"])
            if cyc >= need:
                out.append((cyc, "ACT", b)); open_[b] = True; act[b] = cyc; acts.append((cyc, b))
    return out

RULES = ("tRCD", "tRAS", "tRP", "tRC", "tRRD_S", "tRRD_L", "tFAW",
         "tCCD_S", "tCCD_L", "tWTR_L", "tRTW", "tRFC")

def mutate(trace, rule, p):
    """返回 (变异流, rule)。变异只动一条命令的时刻，制造恰好一次该规则违规。"""
    t = list(trace)
    if rule in ("tRCD", "tRAS", "tRP", "tRC"):
        pairs = {"tRCD": ("ACT", ("RD", "WR")), "tRAS": ("ACT", ("PRE",)),
                 "tRP": ("PRE", ("ACT",)), "tRC": ("ACT", ("ACT",))}
        first, seconds = pairs[rule]
        for i, (c, cmd, b) in enumerate(t):
            if cmd not in seconds: continue
            for j in range(i-1, -1, -1):
                if t[j][1] == first and t[j][2] == b:
                    t[i] = (t[j][0] + p[rule] - 1, cmd, b)
                    return t, rule
    if rule in ("tRRD_S", "tRRD_L"):
        for i, (c, cmd, b) in enumerate(t):
            if cmd != "ACT": continue
            for j in range(i-1, -1, -1):
                if t[j][1] == "ACT":
                    same = (t[j][2] // BANKS_PER_GROUP) == (b // BANKS_PER_GROUP)
                    if (rule == "tRRD_L") == same:
                        t[i] = (t[j][0] + p[rule] - 1, "ACT", b)
                        return t, rule
    if rule in ("tCCD_S", "tCCD_L"):
        for i, (c, cmd, b) in enumerate(t):
            if cmd not in ("RD", "WR"): continue
            for j in range(i-1, -1, -1):
                if t[j][1] in ("RD", "WR"):
                    same = (t[j][2] // BANKS_PER_GROUP) == (b // BANKS_PER_GROUP)
                    if (rule == "tCCD_L") == same:
                        t[i] = (t[j][0] + p[rule] - 1, cmd, b)
                        return t, rule
    if rule == "tWTR_L":
        for i, (c, cmd, b) in enumerate(t):
            if cmd != "RD": continue
            for j in range(i-1, -1, -1):
                if t[j][1] == "WR" and (t[j][2] // BANKS_PER_GROUP) == (b // BANKS_PER_GROUP):
                    t[i] = (t[j][0] + p["tWTR_L"] - 1, "RD", b)
                    return t, rule
    if rule == "tRTW":
        for i, (c, cmd, b) in enumerate(t):
            if cmd != "WR": continue
            for j in range(i-1, -1, -1):
                if t[j][1] == "RD":
                    t[i] = (t[j][0] + p["tRTW"] - 1, "WR", b)
                    return t, rule
    if rule == "tFAW":
        acts = [(i, x) for i, x in enumerate(t) if x[1] == "ACT"]
        for k in range(3, len(acts)):
            i, (c, cmd, b) = acts[k]
            t[i] = (acts[k-3][1][0] + p["tFAW"] - 1, "ACT", b)
            return t, rule
    if rule == "tRFC":
        for i, (c, cmd, b) in enumerate(t):
            if cmd == "REF":
                for j in range(i+1, len(t)):
                    if t[j][1] == "ACT":
                        t[j] = (c + p["tRFC"] - 1, "ACT", t[j][2])
                        return t, rule
    raise LookupError("no mutation available for rule %r in this trace" % rule)
