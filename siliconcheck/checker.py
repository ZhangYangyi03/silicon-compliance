"""siliconcheck.checker -- HBM3 命令流的时序合规检查（流式，无状态外泄）。

只做一件事：按时间顺序吃 (cycle, cmd, bank)，对每条规则维护它需要的历史，
违规立即记录，并同时记录"这条规则被行使了几次"。
后者和前者一样重要：一条从没被行使的规则，等于没验。

范围声明：这里检查的是 *时序规则*，不是协议合法性全集。
不存在"PASS 等于合规"的推论：规则集是白名单，白名单外的一切都不检查。
"""
from collections import defaultdict

BANKGROUPS = 4
BANKS_PER_GROUP = 4
NBANK = BANKGROUPS * BANKS_PER_GROUP

CMDS = ("ACT", "PRE", "RD", "WR", "REF", "NOP")

class Violation:
    __slots__ = ("cycle", "rule", "bank", "slack", "msg")
    def __init__(self, cycle, rule, bank, slack, msg):
        self.cycle, self.rule, self.bank, self.slack, self.msg = cycle, rule, bank, slack, msg
    def as_tuple(self):
        return (self.cycle, self.rule, self.bank, self.slack, self.msg)
    def __repr__(self):
        return "c=%-6d %-11s b%-2d slack=%+d %s" % self.as_tuple()

class Checker:
    def __init__(self, p, record_slack=True):
        self.p = dict(p)
        self.v = []
        self.checks = defaultdict(int)
        self.hits = defaultdict(int)
        self.slack_min = {}
        self.open_ = [False]*NBANK
        self.last_act = [None]*NBANK
        self.last_pre = [None]*NBANK
        self.acts = []              # (cycle, bank)
        self.rdwr = []              # (cycle, bank, kind)
        self.ref_until = None
        self.last_cycle = -1
        self.record_slack = record_slack

    def _gate(self, rule, ok, cycle, bank, slack, msg):
        self.checks[rule] += 1
        self.hits[rule] += 1
        if slack is not None:
            cur = self.slack_min.get(rule)
            if cur is None or slack < cur:
                self.slack_min[rule] = slack
        if not ok:
            self.v.append(Violation(cycle, rule, bank, slack, msg))
        return ok

    def feed(self, cycle, cmd, bank=0):
        p = self.p
        if cmd not in CMDS:
            raise ValueError("unknown command %r" % cmd)
        if cycle < self.last_cycle:
            raise ValueError("trace not time-ordered: %d after %d" % (cycle, self.last_cycle))
        self.last_cycle = cycle
        g = bank // BANKS_PER_GROUP

        if cmd == "ACT":
            if any(self.open_):
                pass
            self._gate("tRC", self.last_act[bank] is None or cycle - self.last_act[bank] >= p["tRC"],
                       cycle, bank, None if self.last_act[bank] is None else cycle - self.last_act[bank] - p["tRC"],
                       "same-bank ACT before tRC")
            self._gate("tRP", self.last_pre[bank] is None or cycle - self.last_pre[bank] >= p["tRP"],
                       cycle, bank, None if self.last_pre[bank] is None else cycle - self.last_pre[bank] - p["tRP"],
                       "ACT before tRP after PRE")
            self._gate("ACT-on-open", not self.open_[bank], cycle, bank, None, "ACT while bank already open")
            window = [c for c, _ in self.acts if c > cycle - p["tFAW"]]
            self._gate("tFAW", len(window) < 4, cycle, bank, 4 - len(window) if window else None,
                       "5th ACT inside tFAW window")
            for c0, b0 in self.acts[-8:]:
                same = (b0 // BANKS_PER_GROUP) == g
                need = p["tRRD_L"] if same else p["tRRD_S"]
                self._gate("tRRD_L" if same else "tRRD_S", cycle - c0 >= need, cycle, bank,
                           cycle - c0 - need, "ACT to ACT too close")
            self.acts.append((cycle, bank))
            self.open_[bank] = True
            self.last_act[bank] = cycle

        elif cmd == "PRE":
            self._gate("PRE-on-closed", self.open_[bank], cycle, bank, None, "PRE while bank closed")
            la = self.last_act[bank]
            self._gate("tRAS", la is None or cycle - la >= p["tRAS"], cycle, bank,
                       None if la is None else cycle - la - p["tRAS"], "PRE before tRAS after ACT")
            self.open_[bank] = False
            self.last_pre[bank] = cycle

        elif cmd in ("RD", "WR"):
            self._gate("RDWR-on-closed", self.open_[bank], cycle, bank, None, "%s while bank closed" % cmd)
            la = self.last_act[bank]
            self._gate("tRCD", la is None or cycle - la >= p["tRCD"], cycle, bank,
                       None if la is None else cycle - la - p["tRCD"], "column cmd before tRCD")
            for c0, b0, k0 in self.rdwr[-8:]:
                same = (b0 // BANKS_PER_GROUP) == g
                need = p["tCCD_L"] if same else p["tCCD_S"]
                self._gate("tCCD_L" if same else "tCCD_S", cycle - c0 >= need, cycle, bank,
                           cycle - c0 - need, "column cmd to column cmd too close")
                if k0 != cmd:
                    rule = "tWTR_L" if k0 == "WR" else "tRTW"
                    need = p[rule]
                    self._gate(rule, cycle - c0 >= need, cycle, bank, cycle - c0 - need,
                               "read/write turnaround too tight")
            self.rdwr.append((cycle, bank, cmd))

        elif cmd == "REF":
            self._gate("REF-on-open", not any(self.open_), cycle, bank, None, "REF with a bank open")
            if self.ref_until is not None:
                self._gate("tRFC", cycle >= self.ref_until, cycle, bank,
                           cycle - self.ref_until, "REF issued during previous tRFC")
            self.ref_until = cycle + p["tRFC"]

        return self

    def close_ref(self, cycle):
        self.ref_until = cycle + self.p["tRFC"]

    def report(self):
        by_rule = defaultdict(int)
        for v in self.v:
            by_rule[v.rule] += 1
        rules = sorted(self.checks)
        return {
            "commands": max(len(self.acts), len(self.rdwr)),
            "checks_total": sum(self.checks.values()),
            "rules_exercised": len([r for r in rules if self.checks[r] > 0]),
            "rules_never_exercised": [r for r in rules if self.checks[r] == 0],
            "violations": [v.as_tuple() for v in self.v],
            "by_rule": dict(by_rule),
            "slack_min": self.slack_min,
        }
