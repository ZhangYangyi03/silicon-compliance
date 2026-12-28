"""siliconcheck.cli -- 一个检查器真正的入口。

    siliconcheck trace <file> [--format vcd|csv|simulator] [--cmd-signal NAME]
                              [--cmd-map map.json] [--bank-signal NAME]
                              [--json] [--sarif out.sarif]
    siliconcheck mask  <file.gds> [--layer 68] [--rule-value 140] [--top NAME]
    siliconcheck selftest

退出码是判据的一部分，CI 里直接当门用：
    0   合规（或只跑了自检且全过）
    1   有违规
    2   输入读不了 / 参数错
    3   规则没被负例覆盖（只有 selftest 会返回这个）

把"读不了"和"有违规"分开，是因为这两件事的处理完全不同：
前者是调用方的问题，后者是被测设计的问题。
"""
import argparse
import json
import os
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

def _load_params(args):
    from .params import load_preset
    p, org, rows = load_preset()
    if args.override:
        with open(args.override, "r", encoding="utf-8") as f:
            p.update(json.load(f))
    return p, rows

def cmd_trace(args):
    from .checker import Checker
    from .readers import read_any, load_cmd_map
    from .sarif import write_sarif, trace_results

    p, rows = _load_params(args)
    kw = {}
    if args.cmd_signal:
        kw["cmd_signal"] = args.cmd_signal
    if args.bank_signal:
        kw["bank_signal"] = args.bank_signal
    if args.cmd_map:
        kw["cmd_map"] = load_cmd_map(args.cmd_map)
    if args.bank_base:
        kw["bank_base"] = args.bank_base
    try:
        events, info = read_any(args.file, fmt=args.format, **kw)
    except Exception as e:
        print("读不了 %s: %s" % (args.file, e), file=sys.stderr)
        return 2
    if not events:
        print("没有解出任何命令事件。info=%s" % info, file=sys.stderr)
        print("这几乎总是命令总线名字或编码表不对——它不会被当成 PASS。", file=sys.stderr)
        return 2

    ck = Checker(p)
    for c, cmd, b in events:
        ck.feed(c, cmd, b)
    rep = ck.report()

    print("文件 %s  [%s]  信号 %s/%s  时基 %s" % (
        os.path.basename(args.file), info["format"],
        info.get("cmd_signal") or "-", info.get("bank_signal") or "-",
        info.get("timescale") or "-"))
    print("命令 %d 条  规则检查 %d 次  行使 %d 条规则  违规 %d 条" % (
        len(events), rep["checks_total"], rep["rules_exercised"], len(rep["violations"])))
    if info.get("undecoded_values"):
        print("未解码的命令总线取值 %d 个（编码表没覆盖）——这些命令没有参与检查" %
              info["undecoded_values"])
    if rep["rules_never_exercised"]:
        print("从未被行使的规则: %s" % ", ".join(rep["rules_never_exercised"]))
    if rep["slack_min"]:
        tight = sorted(rep["slack_min"].items(), key=lambda kv: kv[1])[:5]
        print("最紧的余量(周期): %s" % ", ".join("%s=%+d" % kv for kv in tight))
    for v in rep["violations"][:args.max_show]:
        print("  c=%-8d %-12s b%-3d slack=%+d  %s" % v)
    if len(rep["violations"]) > args.max_show:
        print("  ... 还有 %d 条" % (len(rep["violations"]) - args.max_show))

    if args.sarif:
        write_sarif(args.sarif, trace_results(rep, os.path.basename(args.file)))
        print("SARIF 写到 %s" % args.sarif)
    if args.json:
        print(json.dumps({"info": info, "report": rep}, ensure_ascii=False, indent=1,
                         default=str))
    return 1 if rep["violations"] else 0

def cmd_mask(args):
    from . import gds as G
    from .mask import check
    from .maskparams import load as load_rules
    from .sarif import write_sarif, mask_results
    import time

    p, rows = load_rules(layer=args.layer, strip=args.strip_rules)
    if args.rule_value is not None:
        p = {k: args.rule_value for k in ("min_width", "min_space", "min_notch")}
        p["min_area"] = None
    try:
        structures, units, order = G.read(args.gds)
    except Exception as e:
        print("读不了 %s: %s" % (args.gds, e), file=sys.stderr)
        return 2
    tops = G.top_cells(structures)
    if not tops:
        print("GDS 里没有顶层单元", file=sys.stderr)
        return 2
    top = args.top or tops[0]
    flat = G.flatten(structures, top, layer=args.layer)
    nm = units[0] * 1e9
    polys = [[(x * nm, y * nm) for x, y in q] for _, q, _ in flat]
    t0 = time.time()
    r = check(polys, p, pitch=args.pitch)
    dt = time.time() - t0

    print("GDS %s  单元 %s  层 %s  图形 %d  用时 %.2fs" % (
        os.path.basename(args.gds), top, args.layer, len(polys), dt))
    print("检查 %d 次  违规 %d 条  连通块 %d" % (
        sum(r["checks"].values()), len(r["violations"]), len(r["overlaps"])))
    from collections import Counter
    cnt = Counter(v.rule for v in r["violations"])
    if cnt:
        print("按规则: %s" % ", ".join("%s=%d" % kv for kv in cnt.most_common()))
    for v in r["violations"][:args.max_show]:
        print("  %s" % v)
    if len(r["violations"]) > args.max_show:
        print("  ... 还有 %d 条" % (len(r["violations"]) - args.max_show))
    if args.sarif:
        write_sarif(args.sarif, mask_results(r, os.path.basename(args.gds), top))
        print("SARIF 写到 %s" % args.sarif)
    if args.json:
        print(json.dumps({k: v for k, v in r.items() if k != "violations"},
                         ensure_ascii=False, indent=1, default=str))
    return 1 if r["violations"] else 0

def cmd_selftest(args):
    """三条门：正例零违规、每条规则有负例、参数有等级。CI 就靠它。"""
    from .params import load_preset, tier_census
    from .checker import Checker
    from .trace import legal_trace
    from .negatives import run as run_neg
    from . import mask as M
    from . import maskneg as MN
    from .maskparams import load as load_rules, tier_census as mtier

    rc = 0
    p, org, rows = load_preset()
    tr = legal_trace(2000, p, seed=0)
    ck = Checker(p)
    for c, cmd, b in tr:
        ck.feed(c, cmd, b)
    pos = ck.report()
    print("HBM3 正例: %d 命令 / %d 检查 / 违规 %d" % (len(tr), pos["checks_total"], len(pos["violations"])))
    if pos["violations"]:
        print("  假阳性 %d 条，检查器不可信" % len(pos["violations"]))
        rc = 3
    neg = run_neg(p, verbose=False)
    miss = [r for r, hit, _ in neg if hit < 1]
    print("HBM3 负例: %d/%d 条规则被点亮" % (len(neg) - len(miss), len(neg)))
    if miss:
        print("  没有负例的规则: %s" % ", ".join(miss))
        rc = 3
    cen = tier_census(rows)
    print("HBM3 证据分级: " + "  ".join("%s=%d" % (k, len(v)) for k, v in cen.items()))

    mneg, ctrl = MN.run(100.0, verbose=False)
    mmiss = [r for r, _, ok, _ in mneg if not ok]
    print("掩模 负例: %d/%d 条规则被点亮；正例零违规: %s" % (len(mneg) - len(mmiss), len(mneg), ctrl))
    if mmiss or not ctrl:
        rc = 3
    mp, mrows = load_rules()
    mcen = mtier(mrows)
    print("掩模 证据分级: " + "  ".join("%s=%d" % (k, len(v)) for k, v in mcen.items()))
    return rc

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="siliconcheck")
    sub = ap.add_subparsers(dest="cmd")

    t = sub.add_parser("trace", help="检查一条命令流")
    t.add_argument("file")
    t.add_argument("--format", default="auto", choices=["auto", "vcd", "csv", "simulator"])
    t.add_argument("--cmd-signal")
    t.add_argument("--bank-signal")
    t.add_argument("--cmd-map", help="JSON 文件：{取值: 命令名}")
    t.add_argument("--bank-base", type=int, default=0)
    t.add_argument("--override", help="JSON 文件：覆盖时序参数")
    t.add_argument("--sarif")
    t.add_argument("--json", action="store_true")
    t.add_argument("--max-show", type=int, default=20)

    m = sub.add_parser("mask", help="检查一版 GDS")
    m.add_argument("gds")
    m.add_argument("--layer", type=int, default=68)
    m.add_argument("--top")
    m.add_argument("--pitch", type=float)
    m.add_argument("--rule-value", type=float)
    m.add_argument("--strip-rules", action="store_true")
    m.add_argument("--sarif")
    m.add_argument("--json", action="store_true")
    m.add_argument("--max-show", type=int, default=20)

    sub.add_parser("selftest", help="三条门自检")

    a = ap.parse_args(argv)
    if a.cmd == "trace":
        return cmd_trace(a)
    if a.cmd == "mask":
        return cmd_mask(a)
    if a.cmd == "selftest":
        return cmd_selftest(a)
    ap.print_help()
    return 2
