"""siliconcheck.maskneg -- 掩模规则的负例集（每条规则一个最小反例）。

和 HBM3 那里同一个哲学：一条规则如果没有一个能恰好点亮它的图形，
它就没有被验证过，只是一个打印语句。

每个负例都写明"它到底违反了什么"，以及"在正确的实现下应该命中哪条规则"。
"""
from .mask import check

def _rect(x0, y0, w, h):
    return [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]

def _L(x0, y0, arm_w, arm_h, leg_w, leg_h):
    """L 形，带一个可调的内凹口。"""
    return [(x0, y0), (x0 + arm_w, y0), (x0 + arm_w, y0 + leg_h),
            (x0 + arm_w - leg_w, y0 + leg_h), (x0 + arm_w - leg_w, y0 + arm_h),
            (x0, y0 + arm_h)]

def _U(x0, y0, w, h, arm, mouth):
    """U 形：底部连通，上方开口。两臂内表面相距 = w - 2*arm，等于 mouth 参数口径时请自行换算。"""
    return [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h),
            (x0 + w - arm, y0 + h), (x0 + w - arm, y0 + h * 0.35),
            (x0 + arm, y0 + h * 0.35), (x0 + arm, y0 + h), (x0, y0 + h)]

def cases(limit):
    """返回 [(规则, 说明, 多边形列表, 该负例自己的参数表)]。

    每个负例带自己的阈值，是为了让"目标规则恰好被点亮"成为可判定的事：
    若四条规则共用一个阈值，一个 5nm 细条会同时违反宽度和面积，
    那条负例就没法证明面积规则被验证过。
    """
    s = limit
    return [
        ("min_width", "一条 0.8*limit 宽的细线",
         [_rect(0, 0, s * 0.8, s * 10)],
         dict(min_width=s, min_space=s, min_notch=s, min_area=None)),
        ("min_space", "两块相距 0.5*limit 的方块",
         [_rect(0, 0, s * 4, s * 4), _rect(s * 4 + s * 0.5, 0, s * 4, s * 4)],
         dict(min_width=s, min_space=s, min_notch=s, min_area=None)),
        ("min_notch", "U 形口，口宽 0.4*limit",
         [_U(0, 0, s * 10, s * 10, s * 4.8, s * 0.4)],
         dict(min_width=s, min_space=s, min_notch=s, min_area=None)),
        ("min_area", "一块 2*limit 见方、宽度合规但总面积低于阈值的岛",
         [_rect(0, 0, s * 2, s * 2)],
         dict(min_width=s, min_space=s, min_notch=s, min_area=s * s * 9)),
    ]

def control(limit):
    """正例：所有规则都满足的版图，必须零违规。"""
    return [
        # 两个方块的间距 = 2*limit，宽度 4*limit，面积远超阈值，自身无凹口
        _rect(0, 0, limit * 4, limit * 4),
        _rect(limit * 6, 0, limit * 4, limit * 4),
    ]

def run(limit=100.0, verbose=True):
    p = dict(min_width=limit, min_space=limit, min_notch=limit, min_area=limit * limit * 0.25)
    out = []
    for rule, note, polys, own in cases(limit):
        r = check(polys, own, pitch=None)
        hit = r["checks"][rule]
        caught = [v.rule for v in r["violations"]]
        ok = rule in caught
        extra = [c for c in caught if c != rule]
        out.append((rule, note, ok, extra))
        if verbose:
            print("  %-10s %-34s 目标命中=%s  附带=%s" %
                  (rule, note, "是" if ok else "否", extra or "-"))
    r = check(control(limit), p, pitch=None)
    ctrl_ok = len(r["violations"]) == 0
    if verbose:
        print("  %-10s %-28s %s" % ("control", "全部合规的版图", "零违规" if ctrl_ok else "有假阳性: %s" % r["violations"]))
    return out, ctrl_ok
