import math
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import robo_st200 as rc  # noqa: E402
from test_radar_btc import setup_series  # noqa: E402  (impulso + pullback de compra)

H2 = 2 * 3_600_000
D = 86_400_000
T0 = 20_000 * D


def daily(n=80, first=170.0, last=106.0, t0=T0 - 80 * D, buyers=True):
    """Diário em zigue-zague de first até last (queda: linha de venda da SuperTrend bem acima do preço).

    buyers: nas últimas 10 velas, as de alta têm mais volume (só a abertura muda; a SuperTrend não).
    """
    out = []
    for i in range(n):
        mid = first + (last - first) * i / (n - 1) + 4 * math.sin(i / 2)
        o, vol = mid + 1, 100.0
        if buyers and i >= n - 10 and i % 2 == 0:
            o, vol = mid - 2, 300.0
        out.append((t0 + i * D, o, mid + 2.5, mid - 2.5, mid - 1, vol))
    return out


def bullish(step, n=40, t0=T0 - 40 * 30 * 60_000):
    """Velas com volume comprador (para o painel de volume do 30m e do 4h)."""
    out = []
    for i in range(n):                                   # alta constante: sem rompimento recente da SMA 21
        o = 100.0 + 0.3 * i
        c = o + 0.25 if i % 3 else o - 0.05
        out.append((t0 + i * step, o, max(o, c) + 0.1, min(o, c) - 0.1, c, 300.0 if i % 3 else 50.0))
    return out


def frames(d1=None):
    return {"30m": bullish(30 * 60_000), "4h": bullish(4 * 3_600_000), "1d": d1 or daily()}


class FakeEx:
    def __init__(self, data):
        self.data = data

    def candles(self, symbol, limit, interval="15m"):
        return self.data.get(interval, [])


def make_bot(tmp, data, now):
    bot = rc.Bot(rc.Config(state_file=Path(tmp) / "s.json"))
    bot.exchanges = {"OKX": FakeEx(data)}
    bot.universe = [rc.Market("OKX", "ABC-USDT-SWAP", "ABC", "ABCUSDT", 100.0, 50e6, 2.0)]
    bot.universe_at = now
    sent = []
    bot.notifier.send = lambda text: sent.append(text) or True
    return bot, sent


class SignalTests(unittest.TestCase):
    def test_long_with_target_on_daily_supertrend(self):
        c2h, d1 = setup_series(step=H2, t0=T0), daily()
        signal = rc.build_signal(c2h, frames(d1), rc.Config())
        trend, line = rc.st_line(d1)
        self.assertEqual(trend, -1)
        self.assertEqual(signal.direction, "LONG")
        self.assertAlmostEqual(signal.tps[0], line)
        self.assertGreaterEqual(signal.rr(signal.tps[0]), 4)
        self.assertGreaterEqual(signal.details["room_pct"], 8)
        self.assertLess(signal.stop, signal.details["start"])          # stop além do fundo do rompimento
        self.assertEqual(signal.details["mode"], "CONTRA")
        self.assertTrue(all(signal.details["volume"].values()))

    def test_with_daily_trend_has_no_fixed_target(self):
        c2h = setup_series(step=H2, t0=T0)
        up = daily(first=60.0, last=100.0)                                # diário de alta: linha abaixo
        signal = rc.build_signal(c2h, frames(up), rc.Config())
        self.assertEqual(signal.details["mode"], "FAVOR")
        self.assertEqual(signal.tps, [])
        text = rc.Notifier(rc.Config()).signal_message(
            rc.Market("OKX", "A", "ABC", "ABCUSDT", 100.0, 50e6, 2.0), signal, signal.candle_time_ms)
        self.assertIn("A favor do diário", text)
        self.assertIn("sem alvo fixo", text)

    def test_volume_blocks_without_daily_buyers(self):
        c2h = setup_series(step=H2, t0=T0)
        why = []
        self.assertIsNone(rc.build_signal(c2h, frames(daily(buyers=False)), rc.Config(), why))
        self.assertIn("volume a favor só em 3/4 tempos", why[-1])          # 30m, 2h e 4h ok; o D não

    def test_room_filter(self):
        c2h = setup_series(step=H2, t0=T0)
        why = []
        self.assertIsNone(rc.build_signal(c2h, frames(), rc.Config(min_rr=20), why))
        self.assertIn("espaço até a SuperTrend do D", why[-1])


class ScanTests(unittest.TestCase):
    def test_scan_sends_once_with_full_plan(self):
        c2h = setup_series(step=H2, t0=T0)
        now = c2h[-1][0] + H2 + 20_000
        data = dict(frames(), **{"2h": c2h})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rc, "now_ms", return_value=now):
            bot, sent = make_bot(tmp, data, now)
            bot.scan()
            bot.scan()
            self.assertEqual(len(sent), 1)
            for part in ("🏹 <b>ST LARGE SPREAD</b> — 🟢 LONG", "#ABCUSDT</b> 2h", "Contra o diário",
                         "Volume a favor</b> (últimas 10 velas): 30m ✅ • 2h ✅ • 4h ✅ • D ✅",
                         "BUY LIMIT", "linha da SuperTrend do diário", "−5.00 USDT", "Alavancagem máx.",
                         "Posição:", "o stop vai para a entrada"):
                self.assertIn(part, sent[0])
            trade = next(iter(bot.state.trades.values()))
            self.assertEqual(trade["setup"], "LARGE_SPREAD")
            self.assertEqual(trade["order_type"], "BUY LIMIT (contra o D)")
            self.assertEqual(trade["valid_until_ms"] - trade["created_ms"], 24 * 3_600_000)


class ManagementTests(unittest.TestCase):
    def trade(self, b):
        return {"id": "t", "exchange": "OKX", "symbol": "ABC-USDT-SWAP", "pair": "ABCUSDT", "base": "ABC",
                "direction": "LONG", "setup": "LARGE_SPREAD", "order_type": "BUY LIMIT", "fill_side": "below",
                "entry": 100.0, "stop": 98.0, "current_stop": 98.0, "tps": [120.0], "score": 60, "created_ms": b,
                "session_start_ms": b, "valid_until_ms": b + 24 * 3_600_000, "early_fill": False, "risk_usdt": 5.0,
                "checkpoint_ms": None, "status": "PENDENTE", "result": None, "tp_hits": 0, "filled_ms": None,
                "last_candle_ms": -1, "session": "d", "cancel_level": 130.0, "arm_level": 130.0}

    def test_breakeven_then_trailing_then_stop_in_profit(self):
        b = (int(time.time() * 1000) // 900_000) * 900_000 - 30 * 900_000
        q = 900_000
        trade = self.trade(b)
        candles = [(b, 101, 101.2, 99.8, 100.5, 1), (b + q, 100.5, 103.4, 100.3, 103.2, 1)]
        rc.advance(trade, candles, 336, move_stop_to_entry=False)
        self.assertEqual(trade["status"], "ATIVO")
        events = rc.trail_stop(trade, [], 1.5)                          # 103,4 = 1,7R: stop na entrada
        self.assertEqual(events[0][:2], ("STOP_ENTRADA", 100.0))
        c2h = [(b - (60 - i) * H2, 90 + i * 0.35, 90.6 + i * 0.35 + (i % 3) * 0.2, 89.6 + i * 0.35 - (i % 2) * 0.2,
                90.4 + i * 0.35, 1.0) for i in range(60)]                # 2h subindo até ~111
        trade["best"] = 111.0
        events = rc.trail_stop(trade, c2h, 1.5)
        self.assertEqual(events[0][0], "STOP_SUBIU")
        line = events[0][1]
        self.assertGreater(line, 101.0)
        self.assertEqual(trade["current_stop"], line)
        self.assertEqual(rc.trail_stop(trade, c2h, 1.5), [])            # mesma vela: não repete
        drop = [(b + 2 * q, line + 1, line + 1.2, line - 0.5, line - 0.3, 1)]
        events = rc.advance(trade, drop, 336, move_stop_to_entry=False)
        self.assertEqual(events[0][0], "STOP_MOVEL")
        self.assertGreater(rc.realized_r(trade), 0.5)
        n = rc.Notifier(rc.Config())
        self.assertIn("Stop móvel atingido", n.event_message(trade, "STOP_MOVEL", line, b))
        self.assertIn("garante", n.event_message(trade, "STOP_SUBIU", line, b))
        report = rc.weekly_report([trade], b + 3 * q, "ST LARGE SPREAD", 5.0)
        self.assertIn("Alvo x movimento", report)
        self.assertIn("SuperTrend do 2h", report)


class FavorTradeTests(unittest.TestCase):
    def test_no_target_trade_runs_and_exits_on_volume(self):
        b = (int(time.time() * 1000) // 900_000) * 900_000 - 30 * 900_000
        q = 900_000
        trade = ManagementTests().trade(b)
        trade["tps"] = []
        rc.advance(trade, [(b, 101, 101.2, 99.8, 100.5, 1), (b + q, 100.5, 104.0, 100.3, 103.8, 1)], 336,
                   move_stop_to_entry=False)
        self.assertEqual(trade["status"], "ATIVO")                       # sem alvo: não encerra sozinha
        self.assertEqual(rc.trail_stop(trade, [], 1.5)[0][0], "STOP_ENTRADA")
        sellers = [(b - (12 - i) * 30 * 60_000, 104, 104.2, 103, 103.2 if i % 3 else 104.1, 300.0 if i % 3 else 50.0)
                   for i in range(12)]
        events = rc.exit_on_volume(trade, sellers, sellers, 10)
        self.assertEqual(events[0][0], "SAIDA_VOLUME")
        self.assertEqual(trade["result"], "SAIDA")
        self.assertAlmostEqual(rc.realized_r(trade), (sellers[-1][4] - 100.0) / 2.0)
        self.assertIn("Volume virou contra", rc.Notifier(rc.Config()).event_message(trade, "SAIDA_VOLUME", 103.2, b))
        self.assertIn("A favor do D", rc.weekly_report([trade], b + 3 * q, "ST LARGE SPREAD", 5.0))


if __name__ == "__main__":
    unittest.main()
