"""python -m siliconcheck.audit -- 两个领域共用的验收入口。

三个领域各自的门，加上一个跨领域的门：证据分级。

    python -m siliconcheck.audit --domain hbm3
    python -m siliconcheck.audit --domain mask --gds path/to.gds --layer 68
    python -m siliconcheck.audit --domain all

每个领域都跑同样的三段：
    正例  合规输入必须零违规              ——有假阳性就没有信用
    负例  每条规则一个能恰好点亮它的反例  ——没被点亮的规则等于没验
    覆盖  规则行使次数与最小余量          ——静态检查的盲区必须显式列出

领域二额外加一条：证据分级（JEDEC / MODEL / GUESS / NONE）。
"""
import argparse, json, sys

# Windows 的控制台默认 cp1252，中文标题会直接 UnicodeEncodeError 把 CI 打挂。
# 输出编码是工具的责任，不是调用方的。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

def _hbm3(args):
    from .params import load_preset, tier_census
    from .checker import Checker
    from .trace import legal_trace
    from .negatives import run as run_neg

    p, org, rows = load_preset()
    tr = legal_trace(args.cycles, p, seed=args.seed)
    ck = Checker(p)
    for c, cmd, b in tr:
        ck.feed(c, cmd, b)
    rep = ck.report()

    print("== HBM3 命令流时序")
    print("   正例: %d 条命令, %d 次规则检查, 违规 %d" %
          (len(tr), rep["checks_total"], len(rep["violations"])))
    neg = run_neg(p, verbose=False)
    hit = sum(1 for _, h, _ in neg if h >= 1)
    print("   负例: %d/%d 条规则被最小反例点亮" % (hit, len(neg)))
    print("   覆盖: 行使 %d 条规则; 最小余量(周期) %s" %
          (rep["rules_exercised"], {k: v for k, v in sorted(rep["slack_min"].items())}))
    cen = tier_census(rows)
    print("   证据分级: " + "  ".join("%s=%d" % (k, len(v)) for k, v in cen.items()))
    weak = len(cen["GUESS"]) + len(cen["NONE"])
    print("   其中 GUESS+NONE = %d 项 —— 这一行是这份参数表诚实的部分" % weak)
    ok = not rep["violations"] and hit == len(neg)
    return dict(domain="hbm3", verdict="PASS" if ok else "FAIL",
                commands=len(tr), checks=rep["checks_total"],
                violations=len(rep["violations"]), negative_hit=hit,
                negative_total=len(neg), slack_min=rep["slack_min"],
                tiers={k: len(v) for k, v in cen.items()},
                guess_or_none=cen["GUESS"] + cen["NONE"])

def _mask(args):
    from . import gds as G
    from .mask import check
    from .maskneg import run as run_neg

    from .maskparams import load as load_rules, tier_census as mask_census
    print("== 光刻掩模可制造性")
    limit = args.rule_value
    p, rule_rows = load_rules(layer=args.layer, strip=args.strip_rules)
    if args.rule_value is not None:
        p = {k: args.rule_value for k in ("min_width", "min_space", "min_notch")}
        p["min_area"] = None
    neg_limit = limit if limit is not None else (p.get("min_width") or 140.0)
    neg, ctrl_ok = run_neg(neg_limit, verbose=True)
    hit = sum(1 for _, _, ok, _ in neg if ok)
    print("   负例: %d/%d 条规则被最小反例点亮; 正例零违规: %s" % (hit, len(neg), ctrl_ok))

    cen = mask_census(rule_rows)
    print("   证据分级: " + "  ".join("%s=%d" % (k, len(v)) for k, v in cen.items()))
    out = dict(domain="mask", negative_hit=hit, negative_total=len(neg), control_ok=ctrl_ok,
               tiers={k: len(v) for k, v in cen.items()})
    if args.gds:
        structures, units, order = G.read(args.gds)
        nm = units[0] * 1e9
        tops = G.top_cells(structures)
        top = args.top or tops[0]
        flat = G.flatten(structures, top, layer=args.layer)
        polys = [[(x * nm, y * nm) for x, y in q] for _, q, _ in flat]
        r = check(polys, p, pitch=args.pitch)
        print("   GDS: %s 单元 %s 层 %s -> %d 个图形" % (args.gds, top, args.layer, len(polys)))
        print("   检查: %d 次, 违规 %d 条" % (sum(r["checks"].values()), len(r["violations"])))
        print("   连通块(含重叠合并): %d" % len(r["overlaps"]))
        from collections import Counter
        cnt = Counter(v.rule for v in r["violations"])
        print("   按规则: %s" % (dict(cnt) or "-"))
        for v in r["violations"][:5]:
            print("     ", v)
        out.update(gds=args.gds, top=top, layer=args.layer, polygons=len(polys),
                   violations=len(r["violations"]), by_rule=dict(cnt),
                   slack_min=r["slack_min"], checks=sum(r["checks"].values()))
    ok = hit == len(neg) and ctrl_ok and (out.get("violations", 0) == 0 or not args.gds)
    out["verdict"] = "PASS" if ok else ("FAIL" if (hit < len(neg) or not ctrl_ok) else "REPORTED")
    print("   verdict:", out["verdict"])
    return out

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", default="all", choices=["hbm3", "mask", "all"])
    ap.add_argument("--cycles", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--gds")
    ap.add_argument("--layer", type=int, default=68)
    ap.add_argument("--top")
    ap.add_argument("--pitch", type=float)
    ap.add_argument("--rule-value", type=float, default=None,
                    help="用同一个阈值覆盖四条规则(nm)；不给则用 maskparams 的分层规则")
    ap.add_argument("--strip-rules", action="store_true",
                    help="清空所有规则数值，强制外部提供规则书")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    out = {}
    if a.domain in ("hbm3", "all"):
        out["hbm3"] = _hbm3(a)
        print()
    if a.domain in ("mask", "all"):
        out["mask"] = _mask(a)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0

if __name__ == "__main__":
    sys.exit(main())
