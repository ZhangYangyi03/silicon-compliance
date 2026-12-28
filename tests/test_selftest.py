"""pytest 入口：CI 里跑的就是这几条，和 audit 里的三道门是同一批断言。

不装 pytest 也能跑：python tests/test_selftest.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siliconcheck import mask as M
from siliconcheck import maskneg as MN
from siliconcheck.params import load_preset, tier_census
from siliconcheck.checker import Checker
from siliconcheck.trace import legal_trace
from siliconcheck.negatives import run as run_neg


def test_hbm3_positive_no_false_positive():
    p, org, rows = load_preset()
    tr = legal_trace(3000, p, seed=0)
    ck = Checker(p)
    for c, cmd, b in tr:
        ck.feed(c, cmd, b)
    assert ck.report()["violations"] == []


def test_hbm3_every_rule_has_a_negative():
    p, org, rows = load_preset()
    neg = run_neg(p, verbose=False)
    missed = [r for r, hit, _ in neg if hit < 1]
    assert missed == [], "没有负例的规则等于没验: %s" % missed


def test_hbm3_param_tiers_are_declared():
    p, org, rows = load_preset()
    cen = tier_census(rows)
    assert sum(len(v) for v in cen.values()) == len(rows)


def test_mask_analytic_width():
    for width, limit, should_fail in [(40, 45, True), (40, 30, False), (8, 10, True), (100, 45, False)]:
        poly = [(0, 0), (width, 0), (width, 600), (0, 600)]
        r = M.check([poly], dict(min_width=limit))
        got = [v for v in r["violations"] if v.rule == "min_width"]
        assert bool(got) == should_fail, "width=%s limit=%s 判错" % (width, limit)
        if got:
            assert abs(got[0].measured - width) < width * 0.02


def test_mask_every_rule_has_a_negative():
    neg, ctrl = MN.run(100.0, verbose=False)
    missed = [r for r, _, ok, _ in neg if not ok]
    assert missed == [], "没有负例的规则等于没验: %s" % missed
    assert ctrl is True


def test_mask_control_is_clean():
    r = M.check(MN.control(100.0), dict(min_width=100, min_space=100, min_notch=100,
                                       min_area=100 * 100 * 0.25))
    assert r["violations"] == []


def _fixtures():
    import os
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def test_readers_three_formats_agree():
    """同一份合法 trace 从 CSV / VCD / 模拟器文本进来，必须解出同样的事件。"""
    from siliconcheck.readers import read_any
    fx = _fixtures()
    a, _ = read_any(os.path.join(fx, "legal.csv"))
    b, _ = read_any(os.path.join(fx, "legal.vcd"))
    c, _ = read_any(os.path.join(fx, "legal.trace"))
    assert a == b == c, "三条路解出的命令流不一致:\n%s\n%s\n%s" % (a, b, c)
    assert len(a) == 9


def test_readers_vcd_undecoded_is_counted_not_swallowed():
    """编码表没覆盖的取值必须被计数报出来。静默丢命令 = 假 PASS。"""
    from siliconcheck.readers import read_any
    ev, info = read_any(os.path.join(_fixtures(), "illegal_trcd.vcd"))
    assert info["undecoded_values"] == 1, info
    assert len(ev) == 4


def test_vcd_path_catches_the_injected_violation_and_legal_passes():
    from siliconcheck.readers import read_any
    from siliconcheck.checker import Checker
    from siliconcheck.params import load_preset
    p, _, _ = load_preset()
    fx = _fixtures()

    ck = Checker(p)
    for c, cmd, b in read_any(os.path.join(fx, "legal.vcd"))[0]:
        ck.feed(c, cmd, b)
    assert ck.report()["violations"] == [], "合法 trace 出现假阳性"

    ck = Checker(p)
    for c, cmd, b in read_any(os.path.join(fx, "illegal_trcd.vcd"))[0]:
        ck.feed(c, cmd, b)
    rules = [v[1] for v in ck.report()["violations"]]
    assert rules == ["tRCD"], rules


def test_cli_exit_codes():
    """0=合规 1=有违规 2=读不了。CI 直接拿它当门。"""
    import subprocess
    import sys
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fx = _fixtures()

    def rc(*args):
        return subprocess.run([sys.executable, "-m", "siliconcheck"] + list(args),
                              cwd=root, capture_output=True).returncode

    assert rc("trace", os.path.join(fx, "legal.vcd")) == 0
    assert rc("trace", os.path.join(fx, "illegal_trcd.vcd")) == 1
    assert rc("trace", os.path.join(fx, "nope.vcd")) == 2
    assert rc("selftest") == 0


def test_sarif_shape():
    from siliconcheck.sarif import trace_results
    doc = trace_results({"violations": [(5, "tRCD", 0, -26, "column cmd before tRCD")]}, "x.vcd")
    assert doc["version"] == "2.1.0"
    run = doc["runs"][0]
    assert run["results"][0]["ruleId"] == "tRCD"
    assert run["results"][0]["properties"]["slack"] == -26
    assert run["tool"]["driver"]["rules"] == [{"id": "tRCD", "name": "tRCD"}]


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, "-", e)
    print("%d failure(s)" % fails)
    raise SystemExit(1 if fails else 0)
