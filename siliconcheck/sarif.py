"""siliconcheck.sarif -- 违规输出成 SARIF 2.1.0。

理由是具体的：SARIF 一进 GitHub code scanning，违规就长在被改的那行代码上，
不用谁去读日志。一个检查器的第一个用户往往是通过 PR 注释认识它的。

两个领域的违规映射到同一套 shape：
    ruleId      规则名（tRCD / min_width ...）
    level       warning（间距/宽度这类几何与时序，不是安全漏洞，不该报 error）
    region      startLine 用 1，真实定位在 properties 里（cycle / x,y / slack）
SARIF 的 region 只有文本行号，版图与时序没有"行"，所以坐标放进 properties
并由 message 带出来——不假装它有行号。
"""
import json

SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"

def _doc(results, rules, tool_name="siliconcheck"):
    return {
        "$schema": SCHEMA,
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": tool_name,
                "informationUri": "https://github.com/ZhangYangyi03/silicon-compliance",
                "rules": [{"id": r, "name": r} for r in rules],
            }},
            "results": results,
        }],
    }

def trace_results(report, filename):
    results = []
    by_rule = {}
    for cyc, rule, bank, slack, msg in report["violations"]:
        r = {
            "ruleId": rule,
            "level": "warning",
            "message": {"text": "%s (cycle %d, bank %d, slack %+d)" % (msg, cyc, bank, slack)},
            "locations": [{"physicalLocation": {
                "artifactLocation": {"uri": filename},
                "region": {"startLine": 1},
            }}],
            "properties": {"cycle": cyc, "bank": bank, "slack": slack},
        }
        results.append(r)
        by_rule[rule] = by_rule.get(rule, 0) + 1
    return _doc(results, sorted(by_rule))

def mask_results(report, filename, top):
    results = []
    rules = set()
    for v in report["violations"]:
        rules.add(v.rule)
        results.append({
            "ruleId": v.rule,
            "level": "warning",
            "message": {"text": "%s: measured %.1f nm, limit %.1f nm, at (%.0f, %.0f) in %s"
                                % (v.msg, v.measured, v.limit, v.where[0], v.where[1], top)},
            "locations": [{"physicalLocation": {
                "artifactLocation": {"uri": filename},
                "region": {"startLine": 1},
            }}],
            "properties": {"x_nm": v.where[0], "y_nm": v.where[1],
                           "measured_nm": v.measured, "limit_nm": v.limit, "cell": top},
        })
    return _doc(results, sorted(rules))

def write_sarif(path, doc):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
