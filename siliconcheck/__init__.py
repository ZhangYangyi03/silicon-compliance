"""siliconcheck -- 一个项目、两个领域（HBM3 命令流 / 光刻掩模版图），同一套验收哲学。

共同的那件事只有一个：
    每一条检查规则都必须有一个能恰好点亮它的负例，
    每一个参数数值都必须带着它的证据等级。
没有负例的规则等于没验；没有等级的数值等于猜。

领域一  HBM3 命令流时序    checker / trace / negatives / params
领域二  光刻掩模可制造性    gds / mask / maskneg
统一入口                   python -m siliconcheck.audit --domain hbm3|mask|all
"""
__version__ = "0.2.0"
