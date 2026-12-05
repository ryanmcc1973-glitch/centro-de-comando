"""Aviso de volume de clímax contra (05/12) — igual nos quatro robôs; só avisa, não muda a gestão."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radar_btc  # noqa: E402
import robo_asia  # noqa: E402
import robo_sniper  # noqa: E402
import robo_st200  # noqa: E402

MODS = (robo_sniper, robo_st200, robo_asia, radar_btc)
STEP = 2 * 3_600_000


def falling(last_close_frac=0.8, last_vol=300.0, n=30):
    """Queda de 100 para baixo (volume 100); a última vela faz fundo novo e fecha na fração dada da vela."""
    out, p = [], 100.0
    for i in range(n - 1):
        c = p * 0.99
        out.append((i * STEP, p, p * 1.002, c * 0.998, c, 100.0))
        p = c
    low, high = p * 0.95, p * 1.0
    close = low + last_close_frac * (high - low)
    out.append(((n - 1) * STEP, p, high, low, close, last_vol))
    return out


def trade(direction="SHORT", entry=110.0, stop=115.0, filled_ms=0):
    return {"status": "ATIVO", "direction": direction, "entry": entry, "stop": stop, "filled_ms": filled_ms,
            "pair": "BTCUSDT", "exchange": "OKX", "symbol": "BTC-USDT-SWAP"}


class ClimaxTests(unittest.TestCase):
    def test_buyers_climax_at_the_low_warns_a_short(self):
        for m in MODS:
            self.assertTrue(m.climax_against(falling(), "SHORT"), m.__name__)
            self.assertFalse(m.climax_against(falling(last_vol=150.0), "SHORT"), m.__name__)       # pouco volume
            self.assertFalse(m.climax_against(falling(last_close_frac=0.2), "SHORT"), m.__name__)  # fechou embaixo

    def test_long_is_the_mirror(self):
        cs = [(t, -o, -l, -h, -c, v) for t, o, h, l, c, v in falling()]
        cs = [(t, 200 + o, 200 + h, 200 + l, 200 + c, v) for t, o, h, l, c, v in cs]  # topo com vendedores
        for m in MODS:
            self.assertTrue(m.climax_against(cs, "LONG"), m.__name__)
            self.assertFalse(m.climax_against(cs, "SHORT"), m.__name__)

    def test_check_only_in_profit_once_and_records_r(self):
        for m in MODS:
            t = trade()
            ev = m.climax_check(t, falling(), STEP)
            self.assertEqual(len(ev), 1, m.__name__)
            self.assertGreater(t["climax_r"], 0)
            self.assertEqual(m.climax_check(t, falling(), STEP), [])  # só um aviso por operação
            losing = trade(entry=50.0, stop=55.0)  # vendido abaixo do preço atual: no prejuízo, não avisa
            self.assertEqual(m.climax_check(losing, falling(), STEP), [])
            pending = dict(trade(), status="PENDENTE")
            self.assertEqual(m.climax_check(pending, falling(), STEP), [])

    def test_candle_before_the_fill_does_not_count(self):
        cs = falling()
        t = trade(filled_ms=cs[-1][0] + STEP + 1)
        self.assertEqual(robo_st200.climax_check(t, cs, STEP), [])

    def test_report_line_compares_exit_on_warning_with_management(self):
        closed = dict(trade(), status="ENCERRADO", climax_r=2.0)
        orig = robo_sniper.realized_r
        robo_sniper.realized_r = lambda t: -1.0
        try:
            line = robo_sniper.climax_lines([closed, trade()])
        finally:
            robo_sniper.realized_r = orig
        self.assertIn("1 aviso(s) • saindo no aviso: +2.0R • com a gestão do robô: -1.0R", line)
        self.assertIn("melhor em 1 de 1", line)

    def test_message(self):
        t = trade()
        robo_sniper.climax_check(t, falling(), STEP)
        text = robo_sniper.climax_message("<b>SNIPER</b>", t, t["climax_px"], "2h")
        self.assertIn("Volume de clímax contra no 2h", text)
        self.assertIn("compradores no fundo", text)
        self.assertIn("2,5×", text)


if __name__ == "__main__":
    unittest.main()
