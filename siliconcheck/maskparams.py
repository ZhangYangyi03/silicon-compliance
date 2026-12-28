"""siliconcheck.maskparams -- 掩模规则参数表，带证据分级。

和 HBM3 那边同一套四级。这里必须说清楚一件事：

    sky130 的 140nm 最小宽度不是 JEDEC/晶圆厂签发的设计规则书，
    它是 open_pdks 的 sky130A 技术文件里的一组可读数值。
    对本文件而言它属于 MODEL 级：上游这么写，我照抄，标出出处。

真正做掩模验收时需要的是晶圆厂自己的 DRC rule deck（.lydrc / runset），
那不是公开数据，也不该被猜出来。所以这里的每一条都带 src=None 的版本，
strip=True 时会把所有数值清空，强制调用方提供自己的规则书。
"""
from collections import namedtuple

Rule = namedtuple("Rule", "name value tier src note")

def load(layer=68, source="open_pdks sky130A", strip=False):
    """返回 (params dict, [Rule])。"""
    R = source
    rows = [
        Rule("min_width", 140.0, "MODEL", R + " met1", "met1 最小宽度；met1 是布线主层"),
        Rule("min_space", 140.0, "MODEL", R + " met1", "met1 最小间距"),
        Rule("min_notch", 140.0, "MODEL", R + " met1", "met1 最小凹口"),
        Rule("min_area", 83000.0, "MODEL", R + " met1", "met1 最小面积(约 0.083um2)，待核"),
    ]
    params = {r.name: r.value for r in rows}
    if strip:
        params = {k: None for k in params}
        rows = [r._replace(value=None, tier="NONE", src=None) for r in rows]
    return params, rows

def tier_census(rows):
    out = {}
    for r in rows:
        k = r.tier if r.value is not None else "NONE"
        out.setdefault(k, []).append(r.name)
    return out
