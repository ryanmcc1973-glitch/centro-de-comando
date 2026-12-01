import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radar_btc as rb  # noqa: E402

HALF = 30 * 60_000
HOUR = 3_600_000
T0 = 20_000 * 86_400_000


# ---------------------------------------------------------------- dados sintéticos (Sniper)
def setup_series(step=HALF, t0=T0, base=100.0, pull=(0.994, 0.995, 0.996), pull_vol=40.0, n_flat=60):
    out, p, t = [], base, t0
    for i in range(n_flat):
        o = p
        c = p * (0.999 if i % 3 else 1.0005)
        out.append((t, o, max(o, c) * 1.001, min(o, c) * 0.999, c, 100.0))
        p, t = c, t + step
    for mult, vol in ((1.02, 250.0), (1.012, 180.0), (1.01, 160.0), (1.01, 150.0), (1.008, 140.0)):
        o, c = p, p * mult
        out.append((t, o, c * 1.001, o * 0.999, c, vol))
        p, t = c, t + step
    for mult in pull:
        o, c = p, p * mult
        out.append((t, o, o * 1.0005, c * 0.999, c, pull_vol))
        p, t = c, t + step
    return out


def trend_2h(top=110.0, n=80, t0=T0 - 200 * HOUR, base=95.0):
    out, t = [], t0
    for i in range(n):
        mid = base + (top - base) * (1 - abs(i - n // 2) / (n // 2))
        vol = 100.0 if i <= n // 2 else 10.0
        out.append((t, mid, mid + 0.3, mid - 0.3, mid, vol))
        t += 2 * HOUR
    return out


# ---------------------------------------------------------------- dados sintéticos (ST200)
def bar(t, o, c, v, wick=0.0012):
    up = c >= o
    hi = max(o, c) * (1 + (wick if up else wick * 0.4))
    lo = min(o, c) * (1 - (wick * 0.4 if up else wick))
    return (t, o, hi, lo, c, v)


def base_series(n_zig=5, start=130.0):
    out, p, t = [], start, 0
    for i in range(240):
        o, c = p, p * (0.9988 + 0.0015 * math.sin(i / 3))
        out.append(bar(t, o, c, 100.0))
        p, t = c, t + HALF
    for _ in range(n_zig):
        for _ in range(8):
            o, c = p, p * 1.007
            out.append(bar(t, o, c, 90.0))
            p, t = c, t + HALF
        for _ in range(7):
            o, c = p, p * 0.993
            out.append(bar(t, o, c, 80.0))
            p, t = c, t + HALF
    return out


def extend(candles, moves):
    out, p, t = list(candles), candles[-1][4], candles[-1][0] + HALF
    for m, v in moves:
        o, c = p, p * m
        out.append(bar(t, o, c, v))
        p, t = c, t + HALF
    return out


FULL = [(1.012, 400.0)] * 5 + [(0.993, 60.0)] * 5 + [(1.006, 120.0)] * 3
UP_4H = [(i * 4 * HOUR, 100 + i, 101 + i + (i % 3), 99 + i - (i % 2), 100.5 + i, 1.0) for i in range(80)]


class FakeEx:
    def __init__(self, data):
        self.data, self.excluded = data, []

    def candles(self, symbol, limit, interval="15m"):
        return self.data.get((symbol.split("-")[0].split("_")[0], interval), [])


def make_bot(tmp, data):
    bot = rb.Bot(rb.Config(state_file=Path(tmp) / "s.json"))
    bot.exchanges = {"OKX": FakeEx(data)}
    sent = []
    bot.notifier.send = lambda text: sent.append(text) or True
    return bot, sent


class ScanTests(unittest.TestCase):
    def test_sniper_alert_for_btc_once(self):
        c30 = setup_series()
        data = {("BTC", "30m"): c30, ("BTC", "2h"): trend_2h(top=110.0)}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rb, "now_ms", return_value=c30[-1][0] + HALF + 20_000):
            bot, sent = make_bot(tmp, data)
            bot.scan()
            bot.scan()
        sniper = [m for m in sent if "🎯 Sniper" in m]
        self.assertEqual(len(sniper), 1)
        for part in ("RADAR BTC", "#BTCUSDT", "BUY LIMIT", "topo do 2h", "−5.00 USDT", "⭐⭐ <b>Qualidade:</b>"):
            self.assertIn(part, sniper[0])
        trade = next(iter(bot.state.trades.values()))
        self.assertEqual((trade["robot"], trade["order_type"], trade["stars"]), ("SNIPER", "BUY LIMIT (Sniper)", 2))
        self.assertAlmostEqual(trade["fill_tolerance"], 0.0015)

    def test_st200_pullback_entry_for_sol(self):
        c30 = extend(base_series(5), FULL)
        data = {("SOL", "30m"): c30, ("SOL", "4h"): UP_4H}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rb, "now_ms", return_value=c30[-1][0] + HALF + 20_000):
            bot, sent = make_bot(tmp, data)
            bot.scan()
        st = [m for m in sent if "📈 ST200" in m]
        self.assertEqual(len(st), 1)
        for part in ("#SOLUSDT", "BUY a mercado", "SuperTrend do 4h: compra ✅", "⭐⭐", "volume secando"):
            self.assertIn(part, st[0])
        trade = next(t for t in bot.state.trades.values() if t["robot"] == "ST200")
        self.assertEqual(trade["order_type"], "BUY PULLBACK (ST200)")

    def test_st200_blocked_by_4h_against(self):
        c30 = extend(base_series(5), FULL)
        down = [(c[0], 400 - c[1], 400 - c[3], 400 - c[2], 400 - c[4], c[5]) for c in UP_4H]
        data = {("SOL", "30m"): c30, ("SOL", "4h"): down}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rb, "now_ms", return_value=c30[-1][0] + HALF + 20_000):
            bot, sent = make_bot(tmp, data)
            bot.scan()
        self.assertFalse(any("📈 ST200" in m and "a mercado" in m for m in sent))
        silent = [t for t in bot.state.trades.values() if t.get("silent")]
        self.assertEqual(len(silent), 1)                          # barrado: simulado sem enviar
        self.assertIn("SuperTrend do 4h contra", silent[0]["reasons"])

    def test_st200_stage_messages(self):
        c30 = base_series(3)
        data = {("BTC", "30m"): c30}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rb, "now_ms", return_value=c30[-1][0] + HALF + 20_000):
            bot, sent = make_bot(tmp, data)
            bot.scan()
        self.assertTrue(any("Compressão" in m for m in sent))


class ExtraTests(unittest.TestCase):
    def test_open_trade_warning_and_quality_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot, _ = make_bot(tmp, {})
            bot.state.add({"id": "x", "base": "BTC", "robot": "ST200", "status": "ATIVO", "direction": "SHORT",
                           "created_ms": 0, "session": "d"})
            text = bot.extra_lines("BTC", "LONG", "ST200")
            self.assertIn("lado OPOSTO", text)
            self.assertIn("Sniper e ST200 concordam", bot.quality_line(3, "SNIPER"))

    def test_sniper_blocked_by_4h_is_simulated_silently(self):
        c30 = setup_series()
        down = [(c[0], 400 - c[1], 400 - c[3], 400 - c[2], 400 - c[4], c[5]) for c in UP_4H]
        data = {("BTC", "30m"): c30, ("BTC", "2h"): trend_2h(top=110.0), ("BTC", "4h"): down}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rb, "now_ms", return_value=c30[-1][0] + HALF + 20_000):
            bot, sent = make_bot(tmp, data)
            bot.scan()
        self.assertFalse(any("🎯 Sniper" in m for m in sent))
        trade = next(iter(bot.state.trades.values()))
        self.assertTrue(trade["silent"])
        self.assertEqual(trade["stars"], 0)

    def test_quality_lines(self):
        base = {"direction": "LONG", "entry": 100.0, "stop": 98.0, "tps": [104.0], "status": "ENCERRADO",
                "filled_ms": 1, "tp_hits": 1, "created_ms": 10, "result": "TP1", "exit_price": 104.0}
        trades = [dict(base, stars=3), dict(base, stars=0, tp_hits=0, result="STOP", exit_price=98.0)]
        text = rb.quality_lines(trades, 0)
        self.assertIn("⭐⭐⭐ confluência: 1 • acerto 100% • +2.0R", text)
        self.assertIn("🚫 barrados (não enviados): 1 • acerto 0% • -1.0R", text)
        self.assertIn("⭐⭐ filtros ok: nenhuma encerrada", text)


class TrackTests(unittest.TestCase):
    def test_sniper_and_st200_trades_are_tracked(self):
        import time
        B = (int(time.time() * 1000) // 900_000) * 900_000 - 3_600_000   # datas recentes (a faxina apaga as antigas)
        with tempfile.TemporaryDirectory() as tmp:
            bot, sent = make_bot(tmp, {})
            bot.state.add({"id": "s", "robot": "SNIPER", "exchange": "OKX", "symbol": "BTC-USDT-SWAP", "pair": "BTCUSDT",
                           "base": "BTC", "direction": "LONG", "order_type": "BUY LIMIT (Sniper)", "fill_side": "below",
                           "entry": 100.0, "stop": 98.0, "current_stop": 98.0, "tps": [106.0], "created_ms": B,
                           "session_start_ms": B, "valid_until_ms": B + 40 * 900_000, "early_fill": False, "status": "PENDENTE",
                           "result": None, "tp_hits": 0, "filled_ms": None, "last_candle_ms": -1, "risk_usdt": 5.0,
                           "score": 70, "session": "d", "cancel_level": 103.0, "arm_level": 103.0,
                           "fill_tolerance": 0.0015})
            bot.state.add({"id": "t", "robot": "ST200", "exchange": "OKX", "symbol": "SOL-USDT-SWAP", "pair": "SOLUSDT",
                           "base": "SOL", "tf": "30m", "direction": "LONG", "stage": "PULLBACK",
                           "order_type": "BUY PULLBACK (ST200)", "entry": 100.0, "stop": 98.0, "current_stop": 98.0,
                           "tps": [104.0], "created_ms": B, "until_ms": B + 10 ** 9, "status": "ATIVO", "result": None,
                           "tp_hits": 0, "filled_ms": B, "last_candle_ms": -1, "risk_usdt": 5.0, "score": 0,
                           "session": "d", "armed": True})
            bot.exchanges = {"OKX": FakeEx({
                ("BTC", "15m"): [(B, 101, 101.2, 99.9, 100.5, 1), (B + 900_000, 100.5, 106.5, 100.4, 106, 1)],
                ("SOL", "5m"): [(B, 100, 100.5, 97.5, 98, 1)]})}
            with mock.patch.object(rb, "now_ms", return_value=B + 3 * 900_000):
                bot.track()
            trades = bot.state.trades
            self.assertEqual(trades["s"]["result"], "TP1")
            self.assertEqual(trades["t"]["result"], "STOP")
            self.assertTrue(any("Sniper" in m and "Alvo atingido" in m for m in sent))
            self.assertTrue(any("ST200" in m and "Stop atingido" in m for m in sent))
            self.assertEqual(len(bot.state.data["history"]), 1)   # 70/70 conta só o Sniper
            text = bot.notifier.radar_summary("d", list(trades.values()), bot.blocks())
            self.assertIn("🎯 Sniper</b>: 1 • alvo 1", text)
            self.assertIn("📈 ST200</b>: 1 • alvo 0 • stop 1", text)
            report = rb.weekly_report(list(trades.values()), B + 3 * 900_000, "RADAR BTC", 5.0)
            self.assertIn("BUY LIMIT (Sniper)", report)
            self.assertIn("BUY PULLBACK (ST200)", report)


if __name__ == "__main__":
    unittest.main()
