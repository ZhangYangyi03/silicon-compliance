"""siliconcheck.gds -- 只读 GDSII 解析器（纯标准库）。

只做掩模版图真正需要的事：BOUNDARY(多边形)、PATH(带宽度路线)、
SREF/AREF(层次引用展开)、LAYER/DATATYPE(分层)。它不解释任何工艺含义，
几何就是几何。

与 gdstk / klayout 的关系：这两个都比本文件完整得多，但都是 C++ 扩展或
上千行绑定。掩模检查器要能进 CI、要在只装了 Python 的机器上跑，
这是选它的理由；代价是本文件对 TEXT / BOX 的语义和部分 PATHTYPE 只做
简化处理，README 把它们写成已知缺口而不是静默忽略。
"""
import struct

REC = {
    0x00: "HEADER", 0x01: "BGNLIB", 0x02: "LIBNAME", 0x03: "UNITS",
    0x04: "ENDLIB", 0x05: "BGNSTR", 0x06: "STRNAME", 0x07: "ENDSTR",
    0x08: "BOUNDARY", 0x09: "PATH", 0x0A: "SREF", 0x0B: "AREF",
    0x0C: "TEXT", 0x0D: "LAYER", 0x0E: "DATATYPE", 0x0F: "WIDTH",
    0x10: "XY", 0x11: "ENDEL", 0x12: "SNAME", 0x13: "COLROW",
    0x1A: "PATHTYPE", 0x21: "BOX", 0x22: "BOXTYPE",
    0x1B: "MAG", 0x1C: "ANGLE", 0x1F: "STRANS",
}

class GdsError(Exception):
    pass

class Element:
    __slots__ = ("kind", "layer", "datatype", "pts", "width", "sname", "sxy",
                 "colrow", "pathtype", "mag", "angle", "reflect")
    def __init__(self, kind):
        self.kind = kind
        self.layer = 0
        self.datatype = 0
        self.pts = []
        self.width = 0
        self.sname = ""
        self.sxy = (0, 0)
        self.colrow = (1, 1)
        self.pathtype = 0
        self.mag = 1.0
        self.angle = 0.0
        self.reflect = False

class Structure:
    def __init__(self, name):
        self.name = name
        self.elements = []

def _real(b):
    """GDSII 8 字节 excess-64 浮点。"""
    if b == b"\x00" * 8:
        return 0.0
    sign = -1.0 if b[0] & 0x80 else 1.0
    exp = (b[0] & 0x7F) - 64
    mant = int.from_bytes(b[1:], "big") / float(1 << 56)
    return sign * mant * (16.0 ** exp)

def read(path):
    """解析 .gds，返回 (structures, units, order)。units=(db_unit_in_user, user_unit_in_m)。"""
    data = open(path, "rb").read()
    if len(data) < 6:
        raise GdsError("文件太短: %d 字节" % len(data))
    if data[0:2] != b"\x00\x06" or data[2] != 0x00:
        raise GdsError("不是 GDSII：前 4 字节应为 00 06 00 02")
    structures, order, units = {}, [], (0.001, 1e-9)
    cur, el = None, None
    i, n = 0, len(data)
    while i + 4 <= n:
        _hdr = struct.unpack(">HBB", data[i:i + 4])
        ln = _hdr[0]
        rt = _hdr[1]
        if ln == 0:
            i += 4
            continue
        if ln < 4:
            raise GdsError("记录长度非法 %d @%d" % (ln, i))
        if i + ln > n:
            raise GdsError("记录越界 @%d (len=%d, 文件=%d)" % (i, ln, n))
        body = data[i + 4:i + ln]
        name = REC.get(rt)
        i += ln
        if name is None:
            continue
        if name == "BGNSTR":
            cur = None
        elif name == "STRNAME":
            cur = Structure(body.decode("latin-1").rstrip("\x00"))
        elif name == "ENDSTR":
            if cur is not None:
                structures[cur.name] = cur
                order.append(cur.name)
            cur = None
        elif name in ("BOUNDARY", "PATH", "BOX", "SREF", "AREF"):
            el = Element(name)
        elif name == "ENDEL":
            if el is not None and cur is not None:
                cur.elements.append(el)
            el = None
        elif el is not None:
            if name == "LAYER":
                el.layer = struct.unpack(">h", body)[0]
            elif name == "DATATYPE":
                el.datatype = struct.unpack(">h", body)[0]
            elif name == "WIDTH":
                el.width = struct.unpack(">i", body)[0]
            elif name == "PATHTYPE":
                el.pathtype = struct.unpack(">h", body)[0]
            elif name == "XY":
                vals = struct.unpack(">%di" % (len(body) // 4), body)
                el.pts = [(vals[k], vals[k + 1]) for k in range(0, len(vals), 2)]
                if el.kind == "SREF" and el.pts:
                    el.sxy = el.pts[0]
            elif name == "SNAME":
                el.sname = body.decode("latin-1").rstrip("\x00")
            elif name == "COLROW":
                el.colrow = struct.unpack(">2h", body)
            elif name == "STRANS":
                el.reflect = bool(struct.unpack(">H", body)[0] & 0x8000)
            elif name == "MAG":
                el.mag = _real(body[:8])
            elif name == "ANGLE":
                el.angle = _real(body[:8])
        elif name == "UNITS":
            if len(body) >= 16:
                units = (_real(body[8:16]), _real(body[0:8]))
    return structures, units, order

def path_to_polygon(el):
    """带宽度的 PATH 转多边形。pathtype 0=flush，1/2 的端帽这里都按 flush 处理（保守）。"""
    pts = el.pts
    if len(pts) < 2:
        return []
    hw = el.width / 2.0
    left, right = [], []
    for k in range(len(pts)):
        if k == 0:
            dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
        elif k == len(pts) - 1:
            dx, dy = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
        else:
            dx = pts[k + 1][0] - pts[k - 1][0]
            dy = pts[k + 1][1] - pts[k - 1][1]
        L = (dx * dx + dy * dy) ** 0.5 or 1.0
        nx, ny = -dy / L, dx / L
        left.append((pts[k][0] + nx * hw, pts[k][1] + ny * hw))
        right.append((pts[k][0] - nx * hw, pts[k][1] - ny * hw))
    return left + list(reversed(right))

def _matmul(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)

def _element_xform(el):
    """SREF/AREF 自己的 MAG/ANGLE/reflect，再叠加平移。"""
    import math
    a = el.mag * math.cos(math.radians(el.angle))
    b = el.mag * math.sin(math.radians(el.angle))
    c, d = -b, a
    if el.reflect:
        c, d = -c, -d
    return (a, b, c, d, 0.0, 0.0)

def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)

def flatten(structures, top, layer=None, depth=0, limit=32, xform=None):
    """展开层次引用，返回 [(layer, polygon, kind)]。

    变换真的被作用到每个顶点上。早一版只算了变换矩阵却没应用，
    结果所有镜像与阵列引用都叠在原点，间距检查凭空多出 6 万条违规——
    这条教训写在 README 里：几何检查器的第一个假阳性来自变换，不是规则。
    """
    if top not in structures:
        raise GdsError("找不到单元 %r" % top)
    if depth > limit:
        raise GdsError("层次深度超过 %d，疑似循环引用: %s" % (limit, top))
    m = xform or (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    out = []
    for el in structures[top].elements:
        if el.kind in ("BOUNDARY", "BOX"):
            if layer is not None and el.layer != layer:
                continue
            if len(el.pts) >= 3:
                out.append((el.layer, [_apply(m, x, y) for x, y in el.pts], el.kind))
        elif el.kind == "PATH":
            if layer is not None and el.layer != layer:
                continue
            poly = path_to_polygon(el)
            if len(poly) >= 3:
                out.append((el.layer, [_apply(m, x, y) for x, y in poly], el.kind))
        elif el.kind == "SREF":
            sx, sy = el.sxy
            local = _matmul(m, _matmul(_element_xform(el), (1.0, 0.0, 0.0, 1.0, sx, sy)))
            out.extend(flatten(structures, el.sname, layer, depth + 1, limit, local))
        elif el.kind == "AREF":
            cols, rows = el.colrow
            if len(el.pts) >= 3:
                (x0, y0), (x1, y1), (x2, y2) = el.pts[0], el.pts[1], el.pts[2]
                step_c = ((x1 - x0) / max(cols, 1), (y1 - y0) / max(cols, 1))
                step_r = ((x2 - x0) / max(rows, 1), (y2 - y0) / max(rows, 1))
                for r in range(rows):
                    for c2 in range(cols):
                        ox = x0 + step_c[0] * c2 + step_r[0] * r
                        oy = y0 + step_c[1] * c2 + step_r[1] * r
                        local = _matmul(m, _matmul(_element_xform(el), (1.0, 0.0, 0.0, 1.0, ox, oy)))
                        out.extend(flatten(structures, el.sname, layer, depth + 1, limit, local))
    return out

def top_cells(structures):
    """没有被任何 SREF/AREF 引用的单元 = 可能是顶层。"""
    referenced = set()
    for st in structures.values():
        for el in st.elements:
            if el.kind in ("SREF", "AREF"):
                referenced.add(el.sname)
    return [n for n in structures if n not in referenced]
