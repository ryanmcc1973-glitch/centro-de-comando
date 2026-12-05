"""📡 Radar BTC — especialista em BTC e SOL no 30m, com duas lógicas independentes.

A cada vela de 30m fechada, analisa BTC e SOL (futuros USDT-M da OKX; a MEXC é a reserva) com:

  🎯 Sniper (setup do Bruno Aguiar): rompimento da SMA 21 com volume, confirmação, pullback com volume
     secando; ordem limitada no 0,5/0,618, stop além do fundo/topo do rompimento, alvo que paga >= 1,5R;
     aviso de saída no rompimento contrário.
  📈 ST200 (dica do Daniel): SuperTrend 1-2-10 comprimindo contra a SMA 200 -> avisos de compressão,
     "encostou na 200" e explosão; entrada no pullback depois da explosão, com a SuperTrend do 4h a favor;
     aviso de saída quando o preço perde a 200 com a trend contra.

Os alertas das duas lógicas são independentes; quando as duas apontam o mesmo lado na mesma moeda, o
alerta vem marcado com ⭐ confluência. O relatório semanal separa os resultados de cada uma.

Uso:
  python app.py                 # loop contínuo (modo servidor)
  python app.py --scan-now      # uma varredura agora (teste; não registra)
  python app.py --test-telegram # envia mensagem de teste
  python app.py --report        # envia o relatório semanal agora

Montado por ferramentas/montar_radar_btc.py a partir do Sniper e do SuperTrend 200.
"""
import html
import json
import logging
import os
import re
import sys
import smtplib
import threading
import time
from email.message import EmailMessage
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

BASE_DIR = Path(__file__).resolve().parent

# >>> MAIS FÁCIL: deixe este arquivo como está e ponha os dados em "credenciais_radar.txt", na mesma pasta
#     ou numa pasta "credenciais" ao lado dele
#     (TELEGRAM_TOKEN=..., TELEGRAM_CHAT_ID=..., EMAIL_TO=..., EMAIL_APP_PASSWORD=..., um por linha).
#     Ele vale por cima dos campos abaixo; para atualizar o robô, é só trocar este arquivo. <<<
# >>> PREENCHA AQUI os dados do bot do Telegram (o bot do antigo Radar Lista) <<<
TOKEN = "COLE_AQUI_O_TOKEN_DO_BOTFATHER"
CHAT_ID = "COLE_AQUI_O_CHAT_ID"

# >>> CÓPIA DOS ALERTAS NO GMAIL (para o Claude Duet acompanhar) <<<
# Cada mensagem do Telegram também vai por e-mail, com o assunto começando por "[Robôs]".
# Deixe "COLE_AQUI..." para não mandar e-mail. A senha é a "senha de app" do Google (16 letras),
# não a senha normal do Gmail.
EMAIL_TO = "COLE_AQUI_O_SEU_GMAIL"
EMAIL_APP_PASSWORD = "COLE_AQUI_A_SENHA_DE_APP"
EMAIL_ROBOT = "Radar BTC"

# Moedas e tempo gráfico.
COINS = ["BTC", "SOL"]
TIMEFRAME = "30m"

# Quanto você aceita perder (em USDT) se o stop for atingido.
RISK_USDT = 5.0


# Aviso de volume de clímax contra (05/12): tempo gráfico conferido com a operação no lucro. Só avisa.
CLIMAX_TF = "2h"

# Teto da alavancagem sugerida (a sugestão já deixa a liquidação a pelo menos o dobro da distância do stop).
MAX_LEVERAGE = 125

# O alvo precisa pagar pelo menos este múltiplo do risco.
MIN_RR = 1.5

# True = ao ligar, faz uma varredura de TESTE (não registra). Depois volte para False.
SCAN_NOW_ON_START = False


@dataclass
class Config:
    telegram_token: str = ""
    telegram_chat_id: str = ""
    display_tz: str = "America/Sao_Paulo"
    coins: list = field(default_factory=lambda: list(COINS))
    timeframe: str = TIMEFRAME
    risk_usdt: float = RISK_USDT
    max_leverage: int = MAX_LEVERAGE
    min_rr: float = MIN_RR
    exchange_priority: list = field(default_factory=lambda: ["OKX", "MEXC"])
    extra_block: set = field(default_factory=set)
    mexc_ranking: str = "volume"
    # Sniper
    min_score: int = 60
    entry_valid_hours: int = 6
    fill_tolerance_pct: float = 0.15
    track_hours: int = 72
    block_size: int = 70
    # ST200
    st_htf: str = "4h"
    st_htf_filter: bool = True
    st_track_hours: int = 72
    # Controle
    report_weekday: int = 6     # 6 = domingo
    report_hour_utc: int = 12   # 12 UTC = 09h em Brasília
    scan_now_on_start: bool = SCAN_NOW_ON_START
    close_delay_sec: int = 20
    state_file: Path = BASE_DIR / "state_radar_btc.json"


@dataclass
class SniperCfg:
    """Parâmetros do setup do Sniper (iguais aos do robô Sniper)."""
    vol_mult: float = 1.0
    trigger_window: int = 30
    htf_window: int = 60
    min_retrace: float = 0.236
    dry_max: float = 0.7
    dry_strong: float = 0.5
    pull_peak_max: float = 0.5
    stop_buffer_atr: float = 0.2
    min_stop_pct: float = 0.5
    max_stop_pct: float = 8.0
    min_rr: float = MIN_RR
    # Regras de volume de 04/12 (só no Radar BTC e no ST Large Spread; o robô Sniper segue o clássico)
    breakout_grace: int = 3        # o volume do rompimento pode chegar até 3 velas depois do cruzamento
    pullback_volume: bool = True   # a média do recuo pode passar de 70% da do impulso (travas por vela continuam)


@dataclass
class St200Cfg:
    """Parâmetros do setup do SuperTrend 200 (iguais aos do robô ST200)."""
    window: int = 60
    min_flips: int = 3
    slope_n: int = 10
    compress_gap: float = 3.0
    touch_gap: float = 0.5
    vol_mult: float = 1.0
    pull_window: int = 24
    pull_touch: float = 0.5
    pierce: float = 0.25
    stop_buffer_atr: float = 0.2
    stop_min_atr: float = 1.0
    min_stop_pct: float = 0.3
    max_stop_pct: float = 8.0
    min_rr: float = MIN_RR
    anticipation_entries: bool = False


def _filled(value):
    return "" if value.startswith("COLE_AQUI") else value.strip()


def load_env_file(path):
    """Lê KEY=valor (uma por linha) para o ambiente, sem sobrescrever o que já existe."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config():
    # token, chat_id, Gmail e senha de app (preenchido uma vez no servidor): na pasta do robô ou em credenciais/
    load_env_file(BASE_DIR / "credenciais_radar.txt")
    load_env_file(BASE_DIR / "credenciais" / "credenciais_radar.txt")
    env = lambda *names: next((os.environ[n].strip() for n in names if os.environ.get(n, "").strip()), "")
    return Config(telegram_token=env("TELEGRAM_TOKEN", "TOKEN") or _filled(TOKEN),
                  telegram_chat_id=env("TELEGRAM_CHAT_ID", "CHAT_ID") or _filled(CHAT_ID))
# ---- CORPO ----
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout, force=True)
log = logging.getLogger("radar_btc")

HALF_HOUR_MS = 2 * INTERVAL_MS


def now_ms():
    return int(time.time() * 1000)


def day_key(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def markets_for(base):
    return [Market("OKX", f"{base}-USDT-SWAP", base, f"{base}USDT", 0.0, 1e9, 0.0),
            Market("MEXC", f"{base}_USDT", base, f"{base}USDT", 0.0, 1e9, 0.0)]


def block_stats(history, size):
    out = []
    for n, i in enumerate(range(0, len(history), size), 1):
        rs = [h["r"] for h in history[i:i + size]]
        out.append((n, len(rs), sum(r > 0 for r in rs), sum(rs)))
    return out


def sniper_id(market, signal):
    return f"{market.base}:{signal.direction}:{signal.details['breakout_ms']}"


def quality_lines(trades, since):
    """Resultado por qualidade, incluindo os alertas barrados pelos filtros (simulados sem enviar)."""
    groups = {"⭐⭐⭐ confluência": [], "⭐⭐ filtros ok": [], "🚫 barrados (não enviados)": []}
    names = {3: "⭐⭐⭐ confluência", 2: "⭐⭐ filtros ok", 0: "🚫 barrados (não enviados)"}
    for t in trades:
        if t["created_ms"] < since or "stars" not in t:
            continue
        r = realized_r(t)
        if r is not None:
            groups[names[t["stars"]]].append(r)
    lines = ["<b>Por qualidade</b> (os barrados mostram se os filtros estão ajudando)"]
    for label, rs in groups.items():
        lines.append(_line(label, rs) if rs else f"{label}: nenhuma encerrada")
    return "\n".join(lines)


def novo_lines(trades, since):
    """Sniper do Radar: regras de volume de 04/12 contra o setup clássico (enviados e barrados)."""
    groups = {"🆕 Regras novas de volume": [], "Setup clássico": []}
    for t in trades:
        if t["created_ms"] < since or t.get("robot") != "SNIPER" or "novo" not in t:
            continue
        r = realized_r(t)
        if r is not None:
            groups["🆕 Regras novas de volume" if t["novo"] else "Setup clássico"].append(r)
    if not any(groups.values()):
        return ""
    return "\n".join(["<b>Volume: regras de 04/12</b> (Sniper do Radar)"]
                     + [_line(k, v) for k, v in groups.items() if v])


class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.sn = SniperCfg(min_rr=cfg.min_rr)
        self.st = St200Cfg(min_rr=cfg.min_rr)
        self.exchanges = build_exchanges(cfg)
        self.notifier = Notifier(cfg)
        self.state = State(cfg.state_file)
        for key, default in (("setups", []), ("history", []), ("shadows", []), ("alerted", []), ("last_alert", {})):
            self.state.data.setdefault(key, default)
        self.htf_cache = {}

    # ------------------------------------------------------------ dados
    def candles(self, base, tf, limit, now, fresh=True):
        """(mercado, velas fechadas) na primeira corretora que responder."""
        size = INTERVALS[tf]
        for market in markets_for(base):
            ex = self.exchanges.get(market.exchange)
            if ex is None:
                continue
            try:
                rows = closed_only(ex.candles(market.symbol, limit, tf), now, size)
            except Exception as exc:
                log.warning("%s %s %s: %s", market.exchange, market.symbol, tf, exc)
                continue
            if rows and (not fresh or now - (rows[-1][0] + size) < size):
                return market, rows
        return None, []

    def htf(self, market, tf, now):
        size = INTERVALS[tf]
        key = (market.exchange, market.symbol, tf)
        cached = self.htf_cache.get(key)
        if cached is None or cached[0] != now - now % size:
            try:
                rows = closed_only(self.exchanges[market.exchange].candles(market.symbol, 150, tf), now, size)
            except Exception as exc:
                log.warning("%s %s %s: %s", market.exchange, market.symbol, tf, exc)
                rows = []
            self.htf_cache[key] = (now - now % size, rows)
        return self.htf_cache[key][1]

    def open_trade(self, base, robot, direction=None, silent=False):
        return next((t for t in self.state.open_trades()
                     if t["base"] == base and t.get("robot") == robot and bool(t.get("silent")) == silent
                     and (direction is None or t["direction"] == direction)), None)

    # ------------------------------------------------------------ filtros cruzados
    def htf_trend(self, htf):
        rows = htf.get(self.cfg.st_htf) or []
        return supertrend(rows)[0][-1] if len(rows) >= 30 else 0

    def side_of_200_ok(self, c30, direction):
        """Compra só acima da SMA 200 do 30m (venda só abaixo); sem 200 velas, não bloqueia."""
        closes = [c[C] for c in c30]
        s200 = sma(closes, 200)[-1]
        if s200 is None:
            return True
        return closes[-1] > s200 if direction == "LONG" else closes[-1] < s200

    def st_volume_ok(self, c30, sig):
        """Regra de volume do Sniper no pullback do ST200: nenhuma vela da volta com volume na linha azul ou
        acima, e a maior delas abaixo de metade da maior vela da explosão."""
        short = sig.direction == "SHORT"
        cs = mirror(c30) if short else c30
        top = -sig.details["top"] if short else sig.details["top"]
        k = len(cs) - 1
        idx = [i for i in range(max(0, k - self.st.pull_window - 6), k) if cs[i][H] == top]
        if not idx:
            return True
        i = idx[-1]
        pull = list(range(i + 1, k))
        if not pull:
            return True
        vma = sma([c[V] for c in cs], 20)
        if any(vma[j] is None or cs[j][V] >= vma[j] for j in pull):
            return False
        peak = max(c[V] for c in cs[max(0, i - self.st.pull_window):i + 1])
        return max(cs[j][V] for j in pull) < self.sn.pull_peak_max * peak

    # ------------------------------------------------------------ varredura
    def scan(self, register=True):
        now = now_ms()
        key = day_key(now)
        alerted = set(self.state.data["alerted"]) | set(self.state.data["setups"])
        for base in self.cfg.coins:
            market, c30 = self.candles(base, "30m", 300, now)
            if not c30:
                log.warning("%s: sem velas de 30m", base)
                continue
            created = c30[-1][0] + HALF_HOUR_MS

            # Saída das operações do ST200 abertas nesta moeda (perdeu a 200 com a trend contra).
            for t in self.state.open_trades():
                if t["base"] == base and t.get("robot") == "ST200":
                    events = exit_on_flip(t, c30, lost_200(c30, t["direction"], self.st),
                                          above_200(c30, t["direction"]))
                    if not t.get("silent"):
                        for event, level, ts in events:
                            self.notifier.send(self.notifier.st_event_message(t, event, level, ts + HALF_HOUR_MS))

            htf = {tf: self.htf(market, tf, now) for tf in ("2h", "4h", "1d")}
            trend = self.htf_trend(htf)
            st_raw = st_analyze(c30, self.st)
            st_dirs = {s.direction for s in st_raw}

            # ---- Sniper, conferido pelo ST200 (lado da SMA 200 e SuperTrend do 4h)
            sn = build_signal(c30[-120:], htf, self.sn) if len(htf["2h"]) >= 30 else None
            if sn:
                add_liquidity_score(sn, 1e9)
                if sn.score < self.cfg.min_score or (register and sniper_id(market, sn) in alerted):
                    sn = None
            if sn:
                want = 1 if sn.direction == "LONG" else -1
                reasons = []
                if not (self.side_of_200_ok(c30, sn.direction) or sn.direction in st_dirs):
                    reasons.append("contra a SMA 200 do 30m")
                if trend == -want:
                    reasons.append(f"SuperTrend do {self.cfg.st_htf} contra")
                confluence = sn.direction in st_dirs or bool(self.open_trade(base, "ST200", sn.direction))
                stars = 0 if reasons else (3 if confluence else 2)
                self.send_sniper(market, sn, stars, reasons, created, key, register)

            # ---- ST200, melhorado pelo Sniper (alvo e volume) e conferido pelo 4h
            for sig in st_raw:
                tag = f"{base}:{sig.direction}:{sig.stage}:{sig.episode}"
                if register and (tag in alerted or self.cooling(base, sig, now)):
                    continue
                if not sig.has_plan:
                    log.info("ST200 %s %s %s", base, sig.direction, sig.stage)
                    if self.notifier.send(self.notifier.info_message(market, "30m", sig)) and register:
                        self.state.data["alerted"] = (self.state.data["alerted"] + [tag])[-500:]
                        self.state.data["last_alert"][f"{base}:{sig.direction}:{sig.stage}"] = now
                    continue
                want = 1 if sig.direction == "LONG" else -1
                reasons = []
                if self.cfg.st_htf_filter and trend == -want:
                    reasons.append(f"SuperTrend do {self.cfg.st_htf} contra")
                sig.details["htf"] = (self.cfg.st_htf, trend)
                if not self.st_volume_ok(c30, sig):
                    reasons.append("volume forte no pullback")
                picked = pick_target(htf, sig.direction, sig.entry, sig.risk, sig.details["floor"], sig.details["top"],
                                     self.cfg.min_rr)
                if picked:
                    sig.tps = [picked[0]]
                    sig.details["target_label"] = f"{picked[1]} (alvo do Sniper)"
                confluence = bool((sn and sn.direction == sig.direction) or self.open_trade(base, "SNIPER", sig.direction))
                stars = 0 if reasons else (3 if confluence else 2)
                self.send_st200(market, sig, stars, reasons, tag, created, key, register)
        self.state.save()

    def quality_line(self, stars, robot):
        if stars == 3:
            return "⭐⭐⭐ <b>Qualidade máxima:</b> Sniper e ST200 concordam"
        return ("⭐⭐ <b>Qualidade:</b> " + ("acima/abaixo da SMA 200 certa e SuperTrend do 4h a favor"
                                            if robot == "SNIPER" else
                                            "SuperTrend do 4h a favor, volume secando no pullback"))

    def with_quality(self, text, stars, robot):
        first, rest = text.split("\n", 1)
        return f"{first}\n{self.quality_line(stars, robot)}\n{rest}"

    def send_sniper(self, market, sn, stars, reasons, created, key, register):
        base = market.base
        valid_until = created + self.cfg.entry_valid_hours * 3_600_000
        if not stars:
            log.info("%s Sniper %s barrado (%s): simulado sem enviar", base, sn.direction, "; ".join(reasons))
            if register and not self.open_trade(base, "SNIPER", silent=True):
                self._register_sniper(market, sn, created, valid_until, key, silent=True, stars=0, reasons=reasons)
            return
        if register and self.open_trade(base, "SNIPER"):
            log.info("%s Sniper ignorado: já há ordem/posição do Sniper aberta", base)
            return
        text = self.with_quality(self.notifier.signal_message(market, sn, valid_until), stars, "SNIPER")
        text += self.extra_lines(base, sn.direction, "ST200")
        if sn.details.get("novo"):
            text += "\n\n🆕 <b>Regra nova de volume (04/12):</b> " + " e ".join(sn.details["novo"])
        log.info("SNIPER %s %s %.8g score=%d estrelas=%d", base, sn.direction, sn.entry, sn.score, stars)
        if self.notifier.send(text) and register:
            self._register_sniper(market, sn, created, valid_until, key, silent=False, stars=stars, reasons=[])

    def _register_sniper(self, market, sn, created, valid_until, key, silent, stars, reasons):
        trade = new_trade(market, sn, key, created, created, valid_until, self.cfg.risk_usdt)
        trade.update(robot="SNIPER", order_type=f"{trade['order_type']} (Sniper)", silent=silent, stars=stars,
                     reasons=reasons, novo=sn.details.get("novo") or [], cancel_level=sn.details["end"], arm_level=sn.details["end"],
                     fill_tolerance=self.cfg.fill_tolerance_pct / 100)
        if silent:
            trade["id"] += ":barrado"
        self.state.add(trade)
        self.state.data["setups"] = (self.state.data["setups"] + [sniper_id(market, sn)])[-500:]

    def send_st200(self, market, sig, stars, reasons, tag, created, key, register):
        base = market.base
        if not stars:
            log.info("%s ST200 %s barrado (%s): simulado sem enviar", base, sig.direction, "; ".join(reasons))
            if register and not self.open_trade(base, "ST200", silent=True):
                self._register_st200(market, sig, created, key, silent=True, stars=0, reasons=reasons)
                self.state.data["alerted"] = (self.state.data["alerted"] + [tag])[-500:]
            return
        if register and self.open_trade(base, "ST200"):
            log.info("%s ST200 ignorado: já há operação do ST200 aberta", base)
            return
        text = self.with_quality(self.notifier.st_plan_message(market, "30m", sig), stars, "ST200")
        text += self.extra_lines(base, sig.direction, "SNIPER")
        log.info("ST200 %s %s %s estrelas=%d", base, sig.direction, sig.stage, stars)
        if self.notifier.send(text) and register:
            self._register_st200(market, sig, created, key, silent=False, stars=stars, reasons=[])
            self.state.data["alerted"] = (self.state.data["alerted"] + [tag])[-500:]

    def _register_st200(self, market, sig, created, key, silent, stars, reasons):
        trade = st_new_trade(market, "30m", sig, key, created, self.cfg.risk_usdt, self.cfg.st_track_hours)
        trade.update(robot="ST200", order_type=f"{trade['order_type']} (ST200)", silent=silent, stars=stars,
                     reasons=reasons)
        if silent:
            trade["id"] += ":barrado"
        self.state.add(trade)

    def cooling(self, base, sig, now):
        """Compressão e "encostou": um aviso por moeda e sentido a cada 60 velas (30 horas)."""
        if sig.stage not in ("COMPRESSAO", "ENCOSTOU"):
            return False
        last = self.state.data["last_alert"].get(f"{base}:{sig.direction}:{sig.stage}", 0)
        return now - last < self.st.window * HALF_HOUR_MS

    def extra_lines(self, base, direction, other):
        t = self.open_trade(base, other)
        if not t:
            return ""
        lado = "no mesmo lado" if t["direction"] == direction else "no lado OPOSTO"
        return (f"\n\n⚠️ Já há operação do {'ST200' if other == 'ST200' else 'Sniper'} aberta em {base} "
                f"({t['direction']}, {lado}). Somadas, as duas dobram o risco na moeda.")

    # ------------------------------------------------------------ acompanhamento
    def _record(self, trade):
        if trade.get("robot") != "SNIPER" or trade["status"] != "ENCERRADO" or trade.get("silent"):
            return
        r = realized_r(trade)
        if r is not None:
            self.state.data["history"] = (self.state.data["history"]
                                          + [{"id": trade["id"], "ms": now_ms(), "r": round(r, 3)}])[-2000:]

    def track(self):
        now = now_ms()
        for t in self.state.open_trades():
            ex = self.exchanges.get(t["exchange"])
            try:
                if t.get("robot") == "SNIPER":
                    rows = closed_only(ex.candles(t["symbol"], 100, "15m"), now)
                    events = advance(t, rows, self.cfg.track_hours, move_stop_to_entry=False)
                    if t["status"] == "ATIVO" and t.get("armed_ms"):
                        c30 = closed_only(ex.candles(t["symbol"], 60, "30m"), now, HALF_HOUR_MS)
                        events += exit_on_contrary(t, c30)
                    for event, level, ts in events:
                        if t.get("silent"):
                            continue
                        self.notifier.send(self.notifier.event_message(t, event, level, ts))
                        if event == "SAIDA":
                            self.state.data["shadows"] = (self.state.data["shadows"]
                                                          + [new_shadow(t, ts, self.cfg.track_hours)])[-300:]
                    if events:
                        self._record(t)
                else:
                    rows = closed_only(ex.candles(t["symbol"], 100, "5m"), now, FIVE_MIN_MS)
                    for event, level, ts in st_advance(t, rows):
                        if not t.get("silent"):
                            self.notifier.send(self.notifier.st_event_message(t, event, level, ts))
                robot = "🎯 Sniper" if t.get("robot") == "SNIPER" else "📈 ST200"
                climax_watch(ex, t, now, CLIMAX_TF, INTERVALS[CLIMAX_TF], f"📡 <b>RADAR BTC</b> • {robot}",
                             (lambda _text: None) if t.get("silent") else self.notifier.send)
            except Exception as exc:
                log.warning("%s %s: acompanhamento falhou (%s)", t["exchange"], t["symbol"], exc)
        for sh in self.state.data["shadows"]:
            if not sh["result"]:
                try:
                    rows = closed_only(self.exchanges[sh["exchange"]].candles(sh["symbol"], 100, "15m"), now)
                    advance_shadow(sh, rows)
                except Exception as exc:
                    log.warning("%s: saída antecipada sem dados (%s)", sh["symbol"], exc)
        self.state.save()

    # ------------------------------------------------------------ ciclo
    def blocks(self):
        return block_stats(self.state.data["history"], self.cfg.block_size)

    def cycle(self):
        now = now_ms()
        try:
            self.track()
        except Exception:
            log.exception("Erro no acompanhamento")
        if now % HALF_HOUR_MS < FIVE_MIN_MS:  # a vela de 30m acabou de fechar
            try:
                self.scan()
            except Exception:
                log.exception("Erro na varredura")
        if now % DAY_MS >= 15 * 60_000:
            key = day_key(now - DAY_MS)
            if key not in self.state.data["summaries"]:
                day = self.state.session_trades(key)
                trades = [t for t in day if not t.get("silent")]
                if day:
                    text = self.notifier.radar_summary(key, trades, self.blocks())
                    barrados = len(day) - len(trades)
                    if barrados:
                        text += f"\n\n🚫 Barrados pelos filtros (simulados, não enviados): {barrados}"
                    self.notifier.send(text)
                self.state.data["summaries"].append(key)
                self.state.save()
        self.weekly_report()

    def weekly_report(self, force=False):
        now = now_ms()
        moment = datetime.fromtimestamp(now / 1000, timezone.utc)
        key = week_key(now)
        due = moment.weekday() == self.cfg.report_weekday and moment.hour >= self.cfg.report_hour_utc
        if not force and (not due or key in self.state.data["reports"]):
            return
        everything = list(self.state.trades.values())
        trades = [t for t in everything if not t.get("silent")]
        since = now - 7 * DAY_MS
        week_shadows = [sh for sh in self.state.data["shadows"] if sh["created_ms"] >= since]
        climax = climax_lines([t for t in trades if t["created_ms"] >= since])
        self.notifier.send(weekly_report(trades, now, "RADAR BTC", self.cfg.risk_usdt) + "\n\n"
                           + quality_lines(everything, since) + "\n\n"
                           + (novo_lines(everything, since) + "\n\n" if novo_lines(everything, since) else "")
                           + self.notifier.exit_lines(week_shadows) + "\n\n"
                           + (climax + "\n\n" if climax else "")
                           + self.notifier.block_lines(self.blocks()))
        if not force:
            self.state.data["reports"].append(key)
            self.state.save()

    def run_forever(self):
        c = self.cfg
        self.notifier.send(
            "📡 <b>RADAR BTC online</b> — especialista em " + " e ".join(c.coins) + " no 30m\n"
            "🎯 Sniper (SMA 21 + zona de ouro) • 📈 ST200 (SuperTrend × SMA 200, entrada no pullback) — "
            "cada alerta conferido pela outra lógica: ⭐⭐⭐ confluência • ⭐⭐ filtros ok • barrados são só simulados\n"
            f"Risco {c.risk_usdt:g} USDT por operação • alvo mín. {c.min_rr:g}R"
        )
        if c.scan_now_on_start:
            self.notifier.send("🧪 Varredura de TESTE (sinais não registrados):")
            self.scan(register=False)
        last_slot = None
        while True:
            now = now_ms()
            slot = now - now % FIVE_MIN_MS
            if slot != last_slot and now >= slot + c.close_delay_sec * 1000:
                last_slot = slot
                self.cycle()
            time.sleep(5)


def main(argv):
    cfg = load_config()
    bot = Bot(cfg)
    if "--test-telegram" in argv:
        ok = bot.notifier.send("✅ Radar BTC: teste de conexão com o Telegram.")
        print("Mensagem enviada" if ok else "Falha no envio")
        return
    if "--report" in argv:
        bot.weekly_report(force=True)
        return
    if "--scan-now" in argv:
        bot.scan(register=False)
        return
    while True:
        try:
            bot.run_forever()
        except KeyboardInterrupt:
            log.info("Encerrado pelo usuário")
            return
        except Exception:
            log.exception("Falha inesperada; reiniciando em 30s")
            time.sleep(30)


if __name__ == "__main__":
    main(sys.argv[1:])
