"""Regras de volume de 04/12 (Radar BTC e ST Large Spread). O robô Sniper continua com o setup clássico."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radar_btc as rb  # noqa: E402
import robo_sniper as sniper  # noqa: E402
import robo_st200 as ls  # noqa: E402

STEP = 30 * 60_000


def series(cross_vols, after_closes=None):
    """30 velas caindo devagar (volume 100) e depois o cruzamento da SMA 21 para cima com os volumes dados."""
    out, p, t = [], 100.0, 0
    for i in range(30):
        c = p * (0.999 if i % 2 else 0.9995)
        out.append((t, p, p * 1.001, c * 0.999, c, 100.0))
        p, t = c, t + STEP
    closes = after_closes or [p * (1.01 + 0.004 * i) for i in range(len(cross_vols))]
    for c, v in zip(closes, cross_vols):
        out.append((t, p, max(p, c) * 1.001, min(p, c) * 0.999, c, v))
        p, t = c, t + STEP
    out.append((t, p, p * 1.001, p * 0.999, p, 50.0))  # vela atual (o rompimento precisa ter acontecido antes)
    return out


def breakout(mod, cs, **kw):
    s21 = mod.sma([c[4] for c in cs], 21)
    vma = mod.sma([c[5] for c in cs], 20)
    return mod._breakout(cs, s21, vma, 30, 1.0, **kw)


class BreakoutTests(unittest.TestCase):
    def test_late_volume_counts_with_grace(self):
        cs = series([60, 70, 300])  # cruzou e confirmou sem volume; o volume veio 2 velas depois
        for mod in (rb, ls):
            self.assertEqual(breakout(mod, cs, grace=3), 30)
            self.assertIsNone(breakout(mod, cs, grace=0))

    def test_sniper_keeps_classic_rule(self):
        self.assertIsNone(breakout(sniper, series([60, 70, 300])))
        self.assertEqual(breakout(sniper, series([300, 300, 300])), 30)

    def test_volume_after_falling_back_below_sma_does_not_count(self):
        base = series([60, 70, 300])
        p = base[29][4]
        cs = series([60, 70, 50, 300], after_closes=[p * 1.01, p * 1.012, p * 0.97, p * 1.02])
        # o cruzamento da vela 30 não vale; só o novo cruzamento (vela 33, já com volume)
        self.assertEqual(breakout(ls, cs, grace=3), 33)

    def test_volume_too_late_does_not_count(self):
        self.assertIsNone(breakout(ls, series([60, 70, 70, 70, 70, 300]), grace=3))


class MessageTests(unittest.TestCase):
    def test_large_spread_setup_line_marks_new_rules(self):
        d = {"vol_break": 0.6, "vol_ratio": 1.4, "novo": ["rompimento com volume atrasado", "pullback com volume"]}
        line = ls.Notifier.setup_line(d)
        self.assertIn("o volume veio nas velas seguintes", line)
        self.assertIn("🆕 <b>Regra nova (04/12):</b>", line)
        classic = ls.Notifier.setup_line({"vol_break": 1.8, "vol_ratio": 0.4, "novo": []})
        self.assertIn("com volume 1,8×", classic)
        self.assertNotIn("🆕", classic)

    def test_report_lines_compare_new_and_classic(self):
        base = {"created_ms": 10, "robot": "SNIPER", "status": "ENCERRADO"}
        trades = [dict(base, novo=["pullback com volume"]), dict(base, novo=[]), dict(base)]
        rs = iter([1.6, -1.0])
        orig = rb.realized_r
        rb.realized_r = lambda t: next(rs)
        try:
            text = rb.novo_lines(trades, 0)
        finally:
            rb.realized_r = orig
        self.assertIn("🆕 Regras novas de volume: 1", text)
        self.assertIn("Setup clássico: 1", text)


if __name__ == "__main__":
    unittest.main()
