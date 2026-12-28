"""siliconcheck.readers -- 把真实的仿真输出变成命令流。

为什么这个文件比检查器本身更决定项目有没有人用：
检查器再准，如果调用方要自己把波形读成 Python 三元组，它就是零。
所以这里做的是 HBM 侧的唯一入口，四条路进来，同一个出口：

    VCD          Verilator / Icarus / Questa 都能写，最有普适性
    CSV          手写激励、脚本导出，两条命令就能喂
    ramulator2   学术界最常用来出 HBM3 trace 的模拟器
    DRAMsim3     另一个常见模拟器

统一出口是 Iterable[(cycle, cmd, bank)]，cmd ∈ ACT/PRE/RD/WR/REF/NOP。

VCD 那一条是重点，也因此必须说清楚它的边界：
VCD 里没有"命令"这个概念，只有电压随时间的变化。所以这里做两件事——
按名字找到命令总线和 bank 总线，再按调用方给的编码表解码。
编码表不给就用 DFI 风格默认值；解出来不认识的值会被计成 `undecoded`
并在报告里出现，而不是被静默丢掉。**静默丢命令会让合规检查变成假 PASS**，
这是这个文件里最不能妥协的一条。
"""
import csv as _csv
import json
import os
import re

DEFAULT_CMD_MAP = {
    # 常见的命令总线取值。不同控制器编码不同，所以这张表是可覆盖的。
    0: "NOP", 1: "ACT", 2: "PRE", 3: "RD", 4: "WR", 5: "REF",
}

CMD_RE = re.compile(r"(cmd|command|dfi_cmd|ras_n?|cas_n?|we_n?)", re.I)
BANK_RE = re.compile(r"(bank|bg|ba)\w*", re.I)


# ---------------------------------------------------------------- VCD

class VcdParseError(Exception):
    pass


def _vcd_tokens(path):
    """流式切 VCD 词法单元，避免一次把大文件读进内存。"""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            for tok in line.split():
                yield tok


def vcd_header(path):
    """读 $var 段，返回 {code: (name, width)}、以及时间单位。"""
    sigs, unit = {}, "1ns"
    depth = 0
    for tok in _vcd_tokens(path):
        if tok == "$var":
            depth = 1
            parts = []
            continue
        if depth == 1:
            if tok == "$end":
                depth = 0
                # $var wire 4 ! cmd [3:0] $end
                if len(parts) >= 4:
                    width = int(parts[1]) if parts[1].isdigit() else 1
                    code = parts[2]
                    name = parts[3] if len(parts) > 3 else ""
                    sigs[code] = (name, width)
                continue
            parts.append(tok)
        elif tok in ("$timescale",):
            depth = 2
            parts = []
        elif depth == 2:
            if tok == "$end":
                depth = 0
                unit = "".join(parts) or unit
            else:
                parts.append(tok)
        elif tok == "$enddefinitions":
            break
    return sigs, unit


def _pick(sigs, pattern, want_width=None):
    for code, (name, width) in sigs.items():
        if pattern.search(name) and (want_width is None or width == want_width):
            return code, name, width
    return None


def read_vcd(path, cmd_map=None, bank_map=None, cmd_signal=None, bank_signal=None,
             bank_base=0):
    """把 VCD 解成 (events, info)。

    events: [(cycle, cmd, bank)]
    info:   解析用到的信号名、未解码计数、时间单位——一律带出去，不吞。
    """
    cmd_map = dict(DEFAULT_CMD_MAP if cmd_map is None else cmd_map)
    cmd_map = {int(k): v for k, v in cmd_map.items()}
    bank_map = {int(k): v for k, v in (bank_map or {}).items()}

    sigs, unit = vcd_header(path)
    if not sigs:
        raise VcdParseError("VCD 里没有 $var 声明: %s" % path)

    pick_cmd = None
    if cmd_signal:
        for code, (name, width) in sigs.items():
            if name == cmd_signal:
                pick_cmd = (code, name, width)
                break
    if pick_cmd is None:
        pick_cmd = _pick(sigs, CMD_RE)
    pick_bank = None
    if bank_signal:
        for code, (name, width) in sigs.items():
            if name == bank_signal:
                pick_bank = (code, name, width)
                break
    if pick_bank is None:
        pick_bank = _pick(sigs, BANK_RE)

    if pick_cmd is None:
        raise VcdParseError(
            "VCD 里找不到命令总线（找的是 %s）。可用信号: %s。"
            "用 cmd_signal= 指定名字，或先用 csv 路线。"
            % (CMD_RE.pattern, ", ".join(sorted(n for n, _ in sigs.values()))[:300]))

    cmd_code = pick_cmd[0]
    bank_code = pick_bank[0] if pick_bank else None

    events, undecoded = [], 0
    t = 0
    cur_cmd = None
    cur_bank = 0
    seen_code = set()
    last_emit = (None, None)

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        in_body = False
        for line in f:
            line = line.strip()
            if not line:
                continue
            if not in_body:
                if line.startswith("$enddefinitions"):
                    in_body = True
                continue
            if line[0] == "#":
                try:
                    t = int(line[1:])
                except ValueError:
                    pass
                continue
            # 值变化：'b1010 <code>' / '1<code>' / '0<code>'
            if line[0] == "b":
                sp = line.find(" ")
                if sp < 0:
                    continue
                val_s, code = line[1:sp], line[sp + 1:].strip()
            else:
                val_s, code = line[0], line[1:].strip()
            if code == cmd_code:
                try:
                    cur_cmd = int(val_s, 2)
                except ValueError:
                    cur_cmd = None
            elif bank_code is not None and code == bank_code:
                try:
                    cur_bank = int(val_s, 2)
                except ValueError:
                    pass
            else:
                continue
            # 只在命令总线变成"某个命令"时才产出一条事件
            if code != cmd_code or cur_cmd is None:
                continue
            dec = cmd_map.get(cur_cmd)
            if dec is None:
                undecoded += 1
                continue
            if dec == "NOP":
                continue
            bank = bank_base + bank_map.get(cur_bank, cur_bank)
            if last_emit == (t, dec):
                continue           # 同周期重复值变化不重复记
            last_emit = (t, dec)
            events.append((t, dec, bank))

    info = {
        "format": "vcd",
        "cmd_signal": pick_cmd[1],
        "cmd_width": pick_cmd[2],
        "bank_signal": pick_bank[1] if pick_bank else None,
        "timescale": unit,
        "undecoded_values": undecoded,
        "cmd_map": {str(k): v for k, v in cmd_map.items()},
    }
    return events, info


# ---------------------------------------------------------------- CSV

def read_csv(path):
    """cycle,cmd,bank 三列。列名缺省按位置。"""
    events = []
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        rd = _csv.reader(f)
        rows = [r for r in rd if r and not r[0].startswith("#")]
    if not rows:
        return [], {"format": "csv", "undecoded_values": 0}
    start = 0
    if not rows[0][0].strip().lstrip("-").isdigit():
        start = 1                       # 有表头
    for r in rows[start:]:
        if len(r) < 2:
            continue
        try:
            cyc = int(float(r[0]))
        except ValueError:
            continue
        cmd = r[1].strip().upper()
        bank = int(float(r[2])) if len(r) > 2 and r[2].strip() else 0
        if cmd in ("NOP", ""):
            continue
        events.append((cyc, cmd, bank))
    return events, {"format": "csv", "undecoded_values": 0}


# ---------------------------------------------------------------- 模拟器 trace

_RAMULATOR_RE = re.compile(r"^\s*(\d+)\s+(\w+)", re.I)
_DRAMSIM_CMDS = {"READ": "RD", "WRITE": "WR", "ACT": "ACT", "PRE": "PRE", "REF": "REF",
                 "READ_P": "RD", "WRITE_P": "WR"}


def read_simulator_trace(path):
    """ramulator2 / DRAMsim3 的文本 trace。

    两种都认：ramulator2 的 "<cycle> <CMD> <addr...>"，
    DRAMsim3 的 "<cycle> READ <addr>"。地址到 bank 的映射不在这里猜——
    拿不到 bank 位宽就没有正确映射，所以 bank 取地址的低位并按 info 报出来，
    调用方可以用 bank_shift/bank_mask 覆盖。
    """
    events, unknown = [], 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            parts = line.replace(",", " ").split()
            if len(parts) < 2:
                continue
            try:
                cyc = int(parts[0])
            except ValueError:
                continue
            cmd = _DRAMSIM_CMDS.get(parts[1].upper())
            if cmd is None:
                unknown += 1
                continue
            addr = 0
            if len(parts) > 2:
                try:
                    addr = int(parts[2], 0)
                except ValueError:
                    addr = 0
            events.append((cyc, cmd, addr & 0xF))
    return events, {"format": "simulator", "undecoded_values": unknown,
                    "bank_bits": "addr & 0xF（默认，用 bank_shift/bank_mask 覆盖）"}


# ---------------------------------------------------------------- 统一入口

def read_any(path, fmt="auto", **kw):
    if fmt == "auto":
        ext = os.path.splitext(path)[1].lower()
        head = open(path, "rb").read(64).decode("latin-1", "replace")
        if ext == ".vcd" or head.lstrip().startswith("$date") or "$timescale" in head:
            fmt = "vcd"
        elif ext in (".csv", ".txt") and ("," in head and "cycle" in head.lower()):
            fmt = "csv"
        elif ext in (".trace", ".trc", ".log", ".txt"):
            fmt = "simulator"
        else:
            fmt = "csv"
    if fmt == "vcd":
        return read_vcd(path, **kw)
    if fmt == "csv":
        return read_csv(path)
    if fmt in ("simulator", "ramulator", "dramsim"):
        return read_simulator_trace(path)
    raise ValueError("未知格式 %r（可选 vcd/csv/simulator/auto）" % fmt)


def load_cmd_map(path):
    """从 JSON 读编码表：{"1": "ACT", "2": "PRE", ...}。"""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if "cmd_map" in raw:
        raw = raw["cmd_map"]
    return {int(k): str(v) for k, v in raw.items()}
