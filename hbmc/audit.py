"""python -m hbmc.audit -- 检查器自己的验收（三道门 + 出处门）。

positive  合法流必须零违规。有假阳性，检查器就没有信用。
negative  每条规则一个最小反例，目标规则必须命中。没被点亮过的规则等于没验。
coverage  正例里行使了几条规则、最小时间余量是多少。
provenance 参数表里有多少项没有出处。没有出处的检查器比没有检查器更危险。
"""
import argparse, json, sys
from .params import table, missing
from .checker import Checker
from .trace import legal_trace
from .negatives import run as run_negatives

DEMO_P = dict(tRCD=16, tRP=16, tRAS=36, tRC=52, tRRD_S=6, tRRD_L=9,
              tFAW=32, tCCD_S=4, tCCD_L=6, tWTR_L=12, tRTW=10, tRFC=120, tREFI=3000)

def audit(p=None, cycles=6000, seed=0, verbose=True):
    p = dict(DEMO_P if p is None else p)
    tr = legal_trace(cycles, p, seed=seed)
    ck = Checker(p)
    for c, cmd, b in tr:
        ck.feed(c, cmd, b)
    pos = ck.report()
    val, rows = table(**{k: v for k, v in p.items() if v is not None})
    miss = missing(rows, val)
    neg = run_negatives(p, verbose=verbose)
    neg_ok = [r for r, hit, _ in neg if hit >= 1]
    neg_extra = [(r, e) for r, hit, e in neg if e]
    never = sorted(k for k, v in ck.checks.items() if v == 0)
    verdict = "PASS" if (not pos["violations"] and len(neg_ok) == len(neg)) else "FAIL"
    return dict(commands=len(tr), checks=pos["checks_total"],
                false_positives=len(pos["violations"]),
                rules_exercised=pos["rules_exercised"], rules_never=never,
                slack_min=pos["slack_min"],
                negative_hit=len(neg_ok), negative_total=len(neg),
                negative_crosstalk=[list(x) for x in neg_extra],
                params_without_source=miss, verdict=verdict)

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=6000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    print("== negative: 每条规则一个最小反例")
    r = audit(cycles=a.cycles, seed=a.seed, verbose=True)
    print()
    print("== positive: %d 条命令, %d 次规则检查, 假阳性 %d" %
          (r["commands"], r["checks"], r["false_positives"]))
    print("== coverage: 行使 %d 条规则, 从未行使 %s" % (r["rules_exercised"], r["rules_never"] or "-"))
    print("== 最小时间余量(周期):", {k: v for k, v in sorted(r["slack_min"].items())})
    print("== 负例命中 %d/%d, 附带触发 %d 处" %
          (r["negative_hit"], r["negative_total"], len(r["negative_crosstalk"])))
    print("== 无出处参数 %d 项: %s" % (len(r["params_without_source"]),
                                   ",".join(r["params_without_source"]) or "-"))
    print()
    print("== verdict:", r["verdict"],
          "（含义仅为：在这 %d 条规则的范围内、在这份参数表下，没找到违规）" % r["rules_exercised"])
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    return 0 if r["verdict"] == "PASS" else 1

if __name__ == "__main__":
    sys.exit(main())
