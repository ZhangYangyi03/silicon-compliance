"""siliconcheck.mask -- 光刻掩模版图的可制造性判据（最小宽度/间距/凹口/面积）。

它回答的问题只有一个：
    这版掩模（ILT / OPC / 手工画出来的 GDS）到底能不能被做出来，
    如果做不出来，第一条越界的规则是哪一条、在哪个图形上。

为什么这件事值得单独做：LithoBench 报的是 L2 误差，OpenILT 比的是
EPE 和 PVBand —— 都是"像不像目标"，没有一个说"这版版图能不能造"。
版图不能造，像得再准也是零。

规则实现方式，以及为什么这么选：

    最小间距  min_space   多边形对之间的精确线段距离（无栅格误差）
    最小凹口  min_notch   同一多边形自身非相邻边的距离
    最小宽度  min_width   栅格化 + 精确欧氏距离变换；宽度 = 2 x 最大内切半径
    最小面积  min_area    精确多边形面积（鞋带公式）

只有最小宽度需要栅格，因为内切圆没有闭式解；栅格步长作为参数被显式带出，
并且 audit 会用解析矩形验证"40nm 宽的矩形量出来必须是 40nm，不是 39.7"。
"""
import math

class Violation:
    __slots__ = ("rule", "where", "measured", "limit", "msg")
    def __init__(self, rule, where, measured, limit, msg):
        self.rule, self.where, self.measured = rule, where, measured
        self.limit, self.msg = limit, msg
    def as_tuple(self):
        return (self.rule, tuple(round(v, 1) for v in self.where), self.measured, self.limit, self.msg)
    def __repr__(self):
        return "%s @(%.0f,%.0f) measured=%.1f limit=%.1f %s" % (
            self.rule, self.where[0], self.where[1], self.measured, self.limit, self.msg)

# ---------------- 几何基元（全部纯 Python，坐标=nm） ----------------

def area(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0

def _seg_dist(p1, p2, p3, p4):
    """两线段最近距离。"""
    def pt_seg(p, a, b):
        ax, ay = b[0] - a[0], b[1] - a[1]
        L2 = ax * ax + ay * ay
        if L2 == 0:
            return math.hypot(p[0] - a[0], p[1] - a[1])
        t = max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / L2))
        return math.hypot(p[0] - (a[0] + t * ax), p[1] - (a[1] + t * ay))
    d = min(pt_seg(p1, p3, p4), pt_seg(p2, p3, p4), pt_seg(p3, p1, p2), pt_seg(p4, p1, p2))
    # 相交则为 0
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1, d2 = cross(p3, p4, p1), cross(p3, p4, p2)
    d3, d4 = cross(p1, p2, p3), cross(p1, p2, p4)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return d

def point_in_poly(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside

def poly_dist(a, b):
    """两多边形最近距离（边-边最小值）。返回 (距离, 是否重叠)。

    重叠必须单独识别：重叠的两块版图在合法流里很常见（同一网络的多段、
    GDS 里未合并的重叠图形），把它当成"间距 0 违例"是检查器的假阳性，
    而假阳性会让整个工具失去信用。重叠由规则外单独计数。
    """
    best = float("inf")
    for i in range(len(a)):
        p1, p2 = a[i], a[(i + 1) % len(a)]
        for j in range(len(b)):
            p3, p4 = b[j], b[(j + 1) % len(b)]
            d = _seg_dist(p1, p2, p3, p4)
            if d < best:
                best = d
                if best == 0.0:
                    break
        if best == 0.0:
            break
    if best > 0.0:
        return best, False
    # 零距离：是接触还是包含
    if point_in_poly(a[0], b) or point_in_poly(b[0], a):
        return 0.0, True
    return 0.0, True

def poly_bbox(poly):
    xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)

def _bbox_gap(ba, bb):
    dx = max(0.0, max(ba[0], bb[0]) - min(ba[2], bb[2]))
    dy = max(0.0, max(ba[1], bb[1]) - min(ba[3], bb[3]))
    return math.hypot(dx, dy)

def is_convex(poly):
    """凸多边形没有凹口，直接跳过——否则一个矩形会自己报"凹口=窄边"，
    把 min_width 的事重报一遍。"""
    n = len(poly)
    if n < 4:
        return True
    sign = 0
    for i in range(n):
        a, b, c = poly[i], poly[(i + 1) % n], poly[(i + 2) % n]
        cr = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cr) < 1e-12:
            continue
        s = 1 if cr > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True

def notch(poly):
    """同一多边形自身非相邻边的最近距离。返回 (距离, 位置)。

    相邻边（含首尾那条）必须跳过，否则一个矩形自己就报"凹口 0"——
    这是本文件第一版实际踩过的假阳性。凹口是两个相对边之间的事。
    """
    n = len(poly)
    if n < 4 or is_convex(poly):
        return float("inf"), poly[0]
    best, where = float("inf"), poly[0]
    for i in range(n):
        p1, p2 = poly[i], poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if abs(i - j) == 1 or (i == 0 and j == n - 1) or (j == 0 and i == n - 1):
                continue
            p3, p4 = poly[j], poly[(j + 1) % n]
            d = _seg_dist(p1, p2, p3, p4)
            if d < best:
                best, where = d, ((p1[0] + p3[0]) / 2.0, (p1[1] + p3[1]) / 2.0)
    return best, where

# ---------------- 栅格 + 精确欧氏距离变换 ----------------

def rasterize(polys, bbox, pitch):
    """扫描线填充，返回 (grid, w, h)：grid[y][x] = 1 在图形内。"""
    x0, y0, x1, y1 = bbox
    w = int(math.ceil((x1 - x0) / pitch)) + 2
    h = int(math.ceil((y1 - y0) / pitch)) + 2
    grid = [bytearray(w) for _ in range(h)]
    edges = []
    for poly in polys:
        n = len(poly)
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            if a[1] != b[1]:
                edges.append((a, b))
    for gy in range(h):
        yc = y0 + (gy + 0.5) * pitch
        xs = []
        for a, b in edges:
            ya, yb = a[1], b[1]
            if (ya <= yc < yb) or (yb <= yc < ya):
                t = (yc - ya) / (yb - ya)
                xs.append(a[0] + t * (b[0] - a[0]))
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            i0 = int(math.floor((xs[k] - x0) / pitch))
            i1 = int(math.ceil((xs[k + 1] - x0) / pitch))
            row = grid[gy]
            for gx in range(max(i0, 0), min(i1, w)):
                row[gx] = 1
    return grid, w, h

INF = 1e18

def _dt1d(f):
    """一维平方距离变换（Felzenszwalb & Huttenlocher 下包络法），精确。"""
    n = len(f)
    v = [0] * n
    z = [0.0] * (n + 2)
    k = 0
    v[0] = 0
    z[0] = -INF
    z[1] = INF
    for q in range(1, n):
        while True:
            p_ = v[k]
            s = ((f[q] + q * q) - (f[p_] + p_ * p_)) / (2.0 * q - 2.0 * p_)
            if s <= z[k] and k > 0:
                k -= 1
            else:
                break
        if s <= z[k] and k == 0:
            v[0] = q
            z[0] = -INF
            z[1] = INF
            continue
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = INF
    d = [0.0] * n
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        p_ = v[k]
        d[q] = (q - p_) ** 2 + f[p_]
    return d

def edt_empty(grid, w, h, pitch):
    """到最近"空"像素的精确欧氏距离（nm）。空像素距离为 0，填充像素求距离。"""
    f = [[0.0 if not grid[y][x] else INF for x in range(w)] for y in range(h)]
    for x in range(w):
        col = _dt1d([f[y][x] for y in range(h)])
        for y in range(h):
            f[y][x] = col[y]
    out = [[0.0] * w for _ in range(h)]
    for y in range(h):
        row = _dt1d(f[y])
        out[y] = [math.sqrt(v) * pitch if v < INF else INF for v in row]
    return out

def point_to_poly_boundary(p, poly):
    """点到多边形边界的最短距离（精确）。"""
    best = float("inf")
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        ax, ay = b[0] - a[0], b[1] - a[1]
        L2 = ax * ax + ay * ay
        if L2 == 0:
            d = math.hypot(p[0] - a[0], p[1] - a[1])
        else:
            t = max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / L2))
            d = math.hypot(p[0] - (a[0] + t * ax), p[1] - (a[1] + t * ay))
        if d < best:
            best = d
    return best


def _local_max_radius(poly, seeds, pitch, refine_iters=8):
    """在给定种子里找最大内切半径。

    搜索必须留在多边形内部：最小宽度不是"最远处到边界的距离"，
    而是"最远的内点"到边界的距离。早一版只比较距离不检查内含，
    坐标下降会一路走出图形，半径变成几千 nm —— 掩模检查里最贵的那种错，
    因为它是朝"合规"方向错的（宽度被高估）。
    """
    def f(pt):
        if not point_in_poly(pt, poly):
            return -1.0
        return point_to_poly_boundary(pt, poly)

    best_r, best_at = -1.0, (0.0, 0.0)
    for _, sx, sy in seeds[:4]:
        cx, cy, r = sx, sy, f((sx, sy))
        if r < 0:
            continue
        step = pitch
        for _ in range(refine_iters):
            moved = True
            guard = 0
            while moved and guard < 400:
                moved = False
                guard += 1
                for dx in (-step, 0.0, step):
                    for dy in (-step, 0.0, step):
                        if dx == 0.0 and dy == 0.0:
                            continue
                        rc = f((cx + dx, cy + dy))
                        if rc > r + 1e-12:
                            cx, cy, r, moved = cx + dx, cy + dy, rc, True
            step *= 0.5
        if r > best_r:
            best_r, best_at = r, (cx, cy)
    return best_r, best_at

def _windowed_width(polys, limit, pitch):
    """只对可能违反最小宽度的图形做栅格。

    先估上界：宽度不可能超过 bbox 在任一方向上的跨度。只有这次估计
    低于阈值时才精确求解。这一步不改变结论，只把该算的那几个算出来。
    """
    suspects = []
    for idx, q in enumerate(polys):
        x0, y0, x1, y1 = poly_bbox(q)
        if min(x1 - x0, y1 - y0) < limit:
            suspects.append(idx)
    results = []
    for idx in suspects:
        q = polys[idx]
        x0, y0, x1, y1 = poly_bbox(q)
        pad = max(limit, pitch * 8)
        bb = [x0 - pad, y0 - pad, x1 + pad, y1 + pad]
        local_pitch = pitch
        area_cells = ((bb[2] - bb[0]) / local_pitch) * ((bb[3] - bb[1]) / local_pitch)
        if area_cells > 400000:
            local_pitch = ((bb[2] - bb[0]) * (bb[3] - bb[1]) / 400000.0) ** 0.5
        grid, w, h = rasterize([q], bb, local_pitch)
        dist = edt_empty(grid, w, h, local_pitch)
        seeds = []
        for y in range(h):
            row, rowd = grid[y], dist[y]
            for x in range(w):
                if row[x]:
                    seeds.append((rowd[x], bb[0] + (x + 0.5) * local_pitch,
                                  bb[1] + (y + 0.5) * local_pitch))
        seeds.sort(reverse=True)
        r, at = _local_max_radius(q, seeds, local_pitch)
        results.append((idx, 2.0 * r, at))
    return results

def _grid_index(polys, cell, margin):
    """把多边形按 bbox 装进均匀网格，只比较同格或邻格的对。

    这一步是纯优化：只要查询时把 margin 也覆盖进去，被跳过的对
    距离一定大于 margin，不可能成为违规。
    """
    from collections import defaultdict
    idx = defaultdict(list)
    boxes = [poly_bbox(q) for q in polys]
    for i, b in enumerate(boxes):
        gx0 = int((b[0] - margin) // cell)
        gx1 = int((b[2] + margin) // cell)
        gy0 = int((b[1] - margin) // cell)
        gy1 = int((b[3] + margin) // cell)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                idx[(gx, gy)].append(i)
    return idx, boxes

def _components(polys, boxes, margin):
    """把相互接触/重叠的图形并成一个连通块。

    为什么必须并：GDS 里一条网络常常由十几个矩形拼成，它们彼此接触。
    不并，最小间距就会在"同一条网络的内部接缝"上报警——这类假阳性
    会淹没真违规，是掩模检查器最常见的死法。并完之后仍然只是近似：
    真正的判据是网表连通性，GDS 里没有。这一点写进 README，不藏。
    """
    n = len(polys)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    idx = {}
    cell = max(margin, 1.0)
    for i in range(n):
        b = boxes[i]
        for gx in range(int((b[0] - margin) // cell), int((b[2] + margin) // cell) + 1):
            for gy in range(int((b[1] - margin) // cell), int((b[3] + margin) // cell) + 1):
                idx.setdefault((gx, gy), []).append(i)
    for bucket in idx.values():
        for a_ in range(len(bucket)):
            for b_ in range(a_ + 1, len(bucket)):
                i, j = bucket[a_], bucket[b_]
                if find(i) == find(j):
                    continue
                if _bbox_gap(boxes[i], boxes[j]) > 0.0:
                    continue
                d, ov = poly_dist(polys[i], polys[j])
                if d <= 1e-9:
                    union(i, j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())

# ---------------- 规则 ----------------

RULES = ("min_width", "min_space", "min_notch", "min_area")

def check(polys, p, pitch=None, verbose=False):
    """polys: [[(x_nm, y_nm), ...], ...]。p: 参数 dict（值可为 None=不检查）。

    返回 dict(violations, checks, slack_min, grid_pitch_nm)。
    """
    viol = []
    overlaps = []
    checks = {r: 0 for r in RULES}
    slack = {}

    def gate(rule, ok, where, measured, limit, msg):
        if p.get(rule) is None:
            return
        checks[rule] += 1
        s = measured - limit
        if rule not in slack or s < slack[rule]:
            slack[rule] = s
        if not ok:
            viol.append(Violation(rule, where, measured, limit, msg))

    # 面积
    if p.get("min_area") is not None:
        for poly in polys:
            a = area(poly)
            gate("min_area", a >= p["min_area"], poly_bbox(poly)[:2], a, p["min_area"], "图形面积过小")

    # 间距（不同连通块之间）
    #
    # 两个选择写在这里，因为两个都试过：
    #   * 连通块：GDS 里一条网络常由十几个互相接触的矩形拼成，不并块就会在
    #     内部接缝上报"间距 0"，这类假阳性会淹没真违规。
    #   * O(n^2) + bbox 预筛，而不是均匀网格：实测 610 个图形里存在大量长条，
    #     它们跨上千个格子，网格插入反而制造了 200 万对候选；直接两两比是
    #     18 万对，1.7 秒。图形上到十万级时这里必须换 R 树或条带扫描，
    #     目前规模不需要，README 写了这个界。
    if p.get("min_space") is not None:
        margin = p["min_space"]
        boxes = [poly_bbox(q) for q in polys]
        n = len(polys)
        parent = list(range(n))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # 先并块：只判"接触"，用 bbox 预筛
        for i in range(n):
            bi = boxes[i]
            for j in range(i + 1, n):
                if _bbox_gap(bi, boxes[j]) > 0.0:
                    continue
                d, ov = poly_dist(polys[i], polys[j])
                if d <= 1e-9:
                    union(i, j)

        seen = set()
        for i in range(n):
            bi = boxes[i]
            for j in range(i + 1, n):
                ci, cj = find(i), find(j)
                if ci == cj:
                    continue
                key = (ci, cj) if ci < cj else (cj, ci)
                if key in seen:
                    continue
                if _bbox_gap(bi, boxes[j]) > margin:
                    continue
                d, ov = poly_dist(polys[i], polys[j])
                if ov or d <= 1e-9:
                    continue
                seen.add(key)
                gate("min_space", d >= margin,
                     ((bi[0] + boxes[j][0]) / 2, (bi[1] + boxes[j][1]) / 2),
                     d, margin, "两个图形间距过小")

        groups = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(i)
        overlaps = [g for g in groups.values() if len(g) > 1]

    # 凹口（同一图形自身）
    if p.get("min_notch") is not None:
        for poly in polys:
            d, where = notch(poly)
            if d == float("inf"):
                continue
            gate("min_notch", d >= p["min_notch"], where, d, p["min_notch"], "自身凹口过窄")

    # 宽度：先按上界筛出可疑图形，再对它们做栅格定位 + 精确内切半径确认。
    # 为什么必须栅格：多边形的最大内切圆没有闭式解。
    # 为什么必须再精确一遍：栅格给的是上下界，不是数值；40nm 的矩形必须量出 40nm。
    if p.get("min_width") is not None and polys:
        if pitch is None:
            pitch = max(0.5, p["min_width"] / 20.0)
        for idx, width, at in _windowed_width(polys, p["min_width"], pitch):
            gate("min_width", width >= p["min_width"], at, width, p["min_width"], "图形最窄处宽度不足")
    return dict(violations=viol, checks=checks, slack_min=slack,
                grid_pitch_nm=pitch, overlaps=overlaps)

    return dict(violations=viol, checks=checks, slack_min=slack,
                grid_pitch_nm=pitch, overlaps=overlaps)
