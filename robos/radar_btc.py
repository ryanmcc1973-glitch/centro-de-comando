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

# ======================================================================
# EXCHANGES
# ======================================================================
# Clientes REST públicos (sem chave) dos futuros USDT-M de OKX e MEXC.
#
# Todos devolvem:
#   - top_markets(limit) -> lista de Market ordenada pelo critério de ranking
#   - candles(symbol, limit, interval) -> velas ("15m", "30m", "1h", "2h", "4h" ou "1d", em UTC) em ordem crescente:
#         (open_time_ms, open, high, low, close, volume)
log = logging.getLogger("robo_st200.exchanges")

INTERVAL_MS = 15 * 60 * 1000
HOUR_MS = 60 * 60 * 1000
INTERVALS = {"5m": INTERVAL_MS // 3, "15m": INTERVAL_MS, "30m": 2 * INTERVAL_MS, "1h": HOUR_MS,
             "2h": 2 * HOUR_MS, "4h": 4 * HOUR_MS, "1d": 24 * HOUR_MS, "6h": 6 * HOUR_MS}
STABLES = {"USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDP", "BUSD", "USD1", "PYUSD", "RLUSD", "EUR", "EURI", "USDD"}
# Contratos que não são cripto: ações tokenizadas, índices, commodities, forex e pré-IPO.
# A estratégia parte do comportamento das criptos na Ásia; esses ativos seguem outra
# dinâmica (bolsa americana fechada no horário, gaps, notícias da empresa).
NON_CRYPTO = {
    # ações / ETFs dos EUA (tickers e nomes usados pelas corretoras)
    "TSLA", "TESLA", "NVDA", "NVIDIA", "AAPL", "APPLE", "MSFT", "MICROSOFT", "AMZN", "AMAZON",
    "GOOGL", "GOOG", "GOOGLE", "META", "NFLX", "NETFLIX", "AMD", "INTC", "INTEL", "COIN", "COINBASE",
    "MSTR", "MICROSTRATEGY", "HOOD", "ROBINHOOD", "PLTR", "PALANTIR", "WDC", "MU", "MICRON", "ORCL",
    "ORACLE", "CRCL", "CIRCLE", "BABA", "ALIBABA", "AVGO", "BROADCOM", "TSM", "TSMC", "ASML", "IBM",
    "UBER", "SHOP", "SNOW", "CRWV", "COREWEAVE", "GME", "AMC", "BRK", "JPM", "V", "MA", "DIS", "NKE",
    "SPY", "QQQ", "IWM", "SPX500", "NAS100", "NDX", "US30", "US500", "USTEC", "DJI",
    "SMCI", "ARM", "RDDT", "SNDK", "SBET", "BMNR", "GLXY", "MARA", "RIOT", "CLSK", "IREN",
    # pré-IPO / empresas privadas
    "UNITREE", "MINIMAX", "OPENAI", "SPACEX", "ANTHROPIC", "STRIPE", "DATABRICKS", "BYTEDANCE",
    "ZHIPU", "MOONSHOT", "KIMI", "PERPLEXITY", "XAIAI",
    # commodities e metais
    "XAU", "XAUT", "PAXG", "GOLD", "XAG", "SILVER", "XPT", "PLATINUM", "XPD", "PALLADIUM",
    "ALUMINUM", "ALUMINIUM", "COPPER", "XCU", "NICKEL", "ZINC", "OIL", "WTI", "BRENT", "UKOIL",
    "USOIL", "CL", "NATGAS", "NGAS", "WHEAT", "CORN", "SOYBEAN", "COFFEE", "SUGAR", "COCOA",
    # forex
    "GBP", "JPY", "AUD", "CAD", "CHF", "CNH", "EURUSD", "GBPUSD", "USDJPY",
}
NON_CRYPTO_WORDS = ("stock", "equit", "commodit", "metal", "forex", "fx", "index", "indice", "ipo", "tradfi", "etf")
MULTIPLIER_PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])")


@dataclass(frozen=True)
class Market:
    exchange: str
    symbol: str        # id nativo usado na API da corretora
    base: str          # moeda base normalizada (1000PEPE -> PEPE) para evitar duplicidade
    pair: str          # nome legível, ex.: 1000PEPEUSDT
    last: float
    quote_volume: float
    change_pct: float


class ExchangeError(Exception):
    pass


def normalize_base(base):
    base = base.upper()
    return MULTIPLIER_PREFIX.sub("", base)


def is_tradeable_base(base, extra_block=()):
    base = base.upper()
    if not re.fullmatch(r"[A-Z0-9]{2,20}", base) or base in STABLES or "STOCK" in base:
        return False
    plain = normalize_base(base)
    return plain not in NON_CRYPTO and plain not in extra_block and base not in extra_block


def tagged_non_crypto(detail):
    """Procura marcas de ação/commodity/índice nos campos de categoria de um contrato."""
    for key, value in detail.items():
        if not any(k in key.lower() for k in ("type", "plate", "categ", "zone", "tag", "concept", "sector")):
            continue
        values = value if isinstance(value, (list, tuple)) else [value]
        for v in values:
            if isinstance(v, str) and any(re.search(rf"(^|[^a-z]){w}", v.lower()) for w in NON_CRYPTO_WORDS):
                return True
    return False


def same_asset(a, b):
    """Mesma moeda listada com nomes diferentes (ex.: PUMP na OKX e PUMPFUN na MEXC)?

    Contratos perpétuos do mesmo ativo têm quase o mesmo preço nas corretoras;
    exigir também a mesma variação em 24h evita confundir moedas diferentes que
    por acaso valem o mesmo.
    """
    if a.exchange == b.exchange or a.last <= 0 or b.last <= 0:
        return False
    return abs(a.last / b.last - 1) < 0.005 and abs(a.change_pct - b.change_pct) < 1.5


def closed_only(candles, now_ms, interval_ms=INTERVAL_MS):
    return [c for c in candles if c[0] + interval_ms <= now_ms]


def aggregate(candles, interval_ms):
    """Junta velas menores em velas de interval_ms (alinhadas em UTC); descarta grupos incompletos."""
    if not candles:
        return []
    step = candles[1][0] - candles[0][0] if len(candles) > 1 else interval_ms
    need = max(1, interval_ms // step) if step > 0 else 1
    groups = {}
    for c in candles:
        groups.setdefault(c[0] - c[0] % interval_ms, []).append(c)
    out = []
    for start in sorted(groups):
        g = groups[start]
        if len(g) == need:
            out.append((start, g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g)))
    return out


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


class RateLimiter:
    def __init__(self, per_second):
        self.interval = 1.0 / per_second
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at)
            self.next_at = at + self.interval
        if at > now:
            time.sleep(at - now)


class Exchange:
    name = ""
    base_url = ""
    requests_per_second = 5.0

    def __init__(self, extra_block=()):
        self.extra_block = set(extra_block)
        self.excluded = []  # contratos não-cripto ignorados na última montagem do universo
        self.http = requests.Session()
        self.http.headers["User-Agent"] = "robo-asia/1.0"
        self.limiter = RateLimiter(self.requests_per_second)

    def _get(self, path, params=None, retries=3):
        last_error = None
        for attempt in range(retries):
            self.limiter.wait()
            try:
                response = self.http.get(self.base_url + path, params=params, timeout=15)
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = ExchangeError(f"HTTP {response.status_code}")
                    time.sleep(2 ** attempt + 1)
                    continue
                if response.status_code in (403, 451):
                    raise ExchangeError(f"HTTP {response.status_code} (acesso bloqueado nesta região/IP)")
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                time.sleep(2 ** attempt)
        raise ExchangeError(f"{self.name} {path}: {last_error}")

    def top_markets(self, limit):
        raise NotImplementedError

    def candles(self, symbol, limit, interval="15m"):
        raise NotImplementedError


class OKX(Exchange):
    name = "OKX"
    base_url = "https://www.okx.com"
    requests_per_second = 15.0  # candles: 40 req / 2 s

    def _data(self, path, params=None):
        payload = self._get(path, params)
        if not isinstance(payload, dict) or str(payload.get("code")) != "0":
            raise ExchangeError(f"OKX {path}: {payload.get('msg') if isinstance(payload, dict) else payload}")
        return payload.get("data") or []

    def top_markets(self, limit, min_volume=0.0):
        instruments = self._data("/api/v5/public/instruments", {"instType": "SWAP"})
        usdt = [i for i in instruments
                if i.get("settleCcy") == "USDT" and i.get("state") == "live" and i.get("ctType") == "linear"]
        # instCategory: "1" = cripto; outros valores = ações, commodities, forex etc.
        # Se a maioria não vier como "1", o campo mudou de sentido: não confia nele.
        use_category = sum(str(i.get("instCategory") or "1") == "1" for i in usdt) >= len(usdt) / 2
        if not use_category:
            log.warning("OKX: campo instCategory inesperado; filtrando só pela lista de bloqueio")
        live, self.excluded = set(), []
        for i in usdt:
            base = i["instId"].split("-")[0]
            off_category = use_category and str(i.get("instCategory") or "1") != "1"
            if off_category or tagged_non_crypto(i) or not is_tradeable_base(base, self.extra_block):
                self.excluded.append(base)
                continue
            live.add(i["instId"])
        markets = []
        for t in self._data("/api/v5/market/tickers", {"instType": "SWAP"}):
            inst = t.get("instId", "")
            base = inst.split("-")[0]
            if inst not in live:
                continue
            last, open24 = _f(t.get("last")), _f(t.get("open24h"))
            # Em derivativos, volCcy24h é o volume na moeda base.
            quote_volume = _f(t.get("volCcy24h")) * last
            change = (last / open24 - 1) * 100 if open24 > 0 else 0.0
            market = Market(self.name, inst, normalize_base(base), f"{base}USDT", last, quote_volume, change)
            if last > 0 and quote_volume >= min_volume:
                markets.append(market)
        markets.sort(key=lambda m: m.quote_volume, reverse=True)
        return markets[:limit]

    def candles(self, symbol, limit, interval="15m"):
        bar = {"5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6Hutc", "1d": "1Dutc"}[interval]
        rows = self._data("/api/v5/market/candles", {"instId": symbol, "bar": bar, "limit": min(limit, 300)})
        # A OKX devolve da vela mais nova para a mais antiga.
        return [(int(r[0]), _f(r[1]), _f(r[2]), _f(r[3]), _f(r[4]), _f(r[5])) for r in reversed(rows)]


class MEXC(Exchange):
    name = "MEXC"
    base_url = "https://contract.mexc.com"
    requests_per_second = 8.0  # kline: 20 req / 2 s

    def __init__(self, ranking="gainers", extra_block=()):
        super().__init__(extra_block)
        self.ranking = ranking

    def _data(self, path, params=None):
        payload = self._get(path, params)
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ExchangeError(f"MEXC {path}: resposta inesperada")
        return payload.get("data")

    def top_markets(self, limit, min_volume=0.0):
        enabled, self.excluded = None, []
        try:
            details = self._data("/api/v1/contract/detail") or []
            enabled = set()
            for d in details:
                if d.get("state") != 0 or d.get("settleCoin") != "USDT":
                    continue
                if tagged_non_crypto(d):
                    self.excluded.append(str(d.get("symbol", "")).removesuffix("_USDT"))
                    continue
                enabled.add(d.get("symbol"))
        except ExchangeError as exc:
            log.warning("MEXC: não foi possível ler contratos ativos (%s); usando só o ticker", exc)
        markets = []
        for t in self._data("/api/v1/contract/ticker") or []:
            symbol = str(t.get("symbol", ""))
            if not symbol.endswith("_USDT") or (enabled is not None and symbol not in enabled):
                continue
            base = symbol[:-5]
            if not is_tradeable_base(base, self.extra_block):
                if normalize_base(base) in NON_CRYPTO or base in self.extra_block:
                    self.excluded.append(base)
                continue
            market = Market(self.name, symbol, normalize_base(base), f"{base}USDT", _f(t.get("lastPrice")),
                            _f(t.get("amount24")), _f(t.get("riseFallRate")) * 100)
            if market.last > 0 and market.quote_volume >= min_volume:
                markets.append(market)
        if self.ranking == "volume":
            key = lambda m: m.quote_volume
        elif self.ranking == "movers":
            key = lambda m: abs(m.change_pct)
        else:
            key = lambda m: m.change_pct
        markets.sort(key=key, reverse=True)
        return markets[:limit]

    def candles(self, symbol, limit, interval="15m"):
        if interval in ("2h", "6h"):  # a MEXC não tem velas de 2h/6h: monta a partir das de 1h
            n = INTERVALS[interval] // HOUR_MS
            return aggregate(self.candles(symbol, n * limit + n, "1h"), INTERVALS[interval])[-limit:]
        end = int(time.time())
        start = end - limit * INTERVALS[interval] // 1000
        params = {"interval": {"5m": "Min5", "15m": "Min15", "30m": "Min30", "1h": "Min60", "4h": "Hour4",
                               "1d": "Day1"}[interval], "start": start, "end": end}
        data = self._data(f"/api/v1/contract/kline/{symbol}", params) or {}
        times = data.get("time") or []
        cols = [data.get(k) or [] for k in ("open", "high", "low", "close", "vol")]
        size = min([len(times)] + [len(c) for c in cols])
        return [(int(times[i]) * 1000, _f(cols[0][i]), _f(cols[1][i]), _f(cols[2][i]), _f(cols[3][i]), _f(cols[4][i]))
                for i in range(size)]


def build_exchanges(cfg):
    return {"OKX": OKX(cfg.extra_block), "MEXC": MEXC(cfg.mexc_ranking, cfg.extra_block)}


# ======================================================================
# SNIPER: ESTRATÉGIA
# ======================================================================
# Estratégia do Sniper: setup do Bruno Aguiar (rompimento da SMA 21 + pullback na zona de ouro).
#
# O setup é um só e aparece em todos os tempos gráficos (horários em UTC):
#
#   1. Rompimento: a vela fecha além da SMA 21 ("amarela") com volume na média de 20 ("linha azul")
#      ou acima.
#   2. Confirmação: a vela seguinte fecha do mesmo lado da SMA 21, também com volume na linha azul.
#   3. Fibonacci do fundo do rompimento ao topo do impulso; o pullback volta à zona de ouro
#      (0,5–0,618) com volume secando.
#
# Gatilho e entrada no 30m, nos dois sentidos: os longs e shorts do 30m acontecem "dentro" das
# ondas do 2h e do 4h. Em cada tempo maior o robô identifica o setup ativo (o último rompimento
# confirmado, em qualquer sentido) e a fase dele: IMPULSO, PULLBACK, ZONA (0,5–0,618), PROFUNDO
# (0,618–0,786) ou INVALIDADO (além do 0,786). O diário é só contexto.
#
# Para não duplicar código, a venda é a compra no gráfico espelhado (preços com sinal trocado).
T, O, H, L, C, V = range(6)
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS

PHASES = ("IMPULSO", "PULLBACK", "ZONA", "PROFUNDO", "INVALIDADO")


# ------------------------------------------------------------------ indicadores

def sma(values, period):
    out, total = [None] * len(values), 0.0
    for i, x in enumerate(values):
        total += x
        if i >= period:
            total -= values[i - period]
        if i >= period - 1:
            out[i] = total / period
    return out


def atr(candles, period=14):
    """ATR de Wilder; None até ter `period` velas."""
    out = [None] * len(candles)
    trs = []
    for i, c in enumerate(candles):
        prev = candles[i - 1][C] if i else c[C]
        trs.append(max(c[H] - c[L], abs(c[H] - prev), abs(c[L] - prev)))
        if i == period - 1:
            out[i] = sum(trs) / period
        elif i >= period:
            out[i] = (out[i - 1] * (period - 1) + trs[i]) / period
    return out


def pivot_supertrend(candles, pp=1, factor=2.0, period=10):
    """Pivot Point SuperTrend (1-2-10), mesma lógica do indicador do TradingView: +1 alta, -1 baixa."""
    n = len(candles)
    if n < period + 2 * pp + 3:
        return [0] * n
    h = [c[H] for c in candles]
    lo = [c[L] for c in candles]
    cl = [c[C] for c in candles]
    tr = [h[0] - lo[0]] + [max(h[i] - lo[i], abs(h[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])) for i in range(1, n)]
    a = [None] * n
    a[period - 1] = sum(tr[:period]) / period
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    center = None
    tup, tdn, trend = [None] * n, [None] * n, [1] * n
    for i in range(n):
        j = i - pp
        last = None
        if j - pp >= 0:
            wh, wl = h[j - pp:i + 1], lo[j - pp:i + 1]
            if h[j] == max(wh) and wh.count(h[j]) == 1:
                last = h[j]
            elif lo[j] == min(wl) and wl.count(lo[j]) == 1:
                last = lo[j]
        if last is not None:
            center = last if center is None else (center * 2 + last) / 3
        up = center - factor * a[i] if center is not None and a[i] is not None else None
        dn = center + factor * a[i] if center is not None and a[i] is not None else None
        if i == 0:
            tup[i], tdn[i] = up, dn
            continue
        tup[i] = max(up, tup[i - 1]) if (up is not None and tup[i - 1] is not None and cl[i - 1] > tup[i - 1]) else up
        tdn[i] = min(dn, tdn[i - 1]) if (dn is not None and tdn[i - 1] is not None and cl[i - 1] < tdn[i - 1]) else dn
        if tdn[i - 1] is not None and cl[i] > tdn[i - 1]:
            trend[i] = 1
        elif tup[i - 1] is not None and cl[i] < tup[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    return trend


def mirror(candles):
    """Gráfico espelhado: a venda vira compra (máxima e mínima trocam de lugar)."""
    return [(c[T], -c[O], -c[L], -c[H], -c[C], c[V]) for c in candles]


def swing_highs(candles, width=2):
    return [candles[i][H] for i in range(width, len(candles) - width)
            if candles[i][H] >= max(c[H] for c in candles[i - width:i])
            and candles[i][H] > max(c[H] for c in candles[i + 1:i + width + 1])]


# ------------------------------------------------------------------ setup em um tempo gráfico

@dataclass
class Setup:
    """Setup ativo num tempo gráfico, em preços originais.

    start: fundo do rompimento (no SHORT, o topo); end: topo do impulso (no SHORT, o fundo).
    """
    direction: str
    phase: str
    start: float
    end: float
    retrace: float
    breakout_ms: int
    vol_break: float
    vol_ratio: float
    b: int = 0
    p: int = 0

    def level(self, r):
        return self.end - r * (self.end - self.start)


def _breakout(cs, s21, vma, window, vol_mult, grace=0):
    """Último rompimento confirmado (no espaço de compra) nas últimas `window` velas; índice ou None.

    Clássico: a vela que cruza a SMA 21 e a seguinte fecham acima dela, as duas com volume na linha azul ou acima.
    Regra de 04/12 (grace > 0): as duas primeiras velas fecham acima da SMA 21 e o volume na linha azul pode
    chegar até `grace` velas depois do cruzamento, desde que nenhuma vela feche de volta abaixo da SMA 21 antes.
    """
    k = len(cs) - 1
    for b in range(k - 1, max(k - window, 21), -1):
        if None in (s21[b], s21[b - 1], s21[b + 1], vma[b], vma[b + 1]) or vma[b] <= 0:
            continue
        if not (cs[b][C] > s21[b] and cs[b - 1][C] <= s21[b - 1] and cs[b + 1][C] > s21[b + 1]):
            continue
        if cs[b][V] >= vol_mult * vma[b] and cs[b + 1][V] >= vol_mult * vma[b + 1]:
            return b
        for j in range(b, min(b + grace, k - 1) + 1):
            if s21[j] is None or vma[j] is None or cs[j][C] <= s21[j]:
                break
            if cs[j][V] >= vol_mult * vma[j]:
                return b
    return None


def _setup_long(cs, b, s21, vma):
    """Fase do setup de compra que rompeu em b (cs no espaço de compra)."""
    k = len(cs) - 1
    start = min(c[L] for c in cs[max(0, b - 10):b + 1])
    p = max(range(b, k + 1), key=lambda i: cs[i][H])
    end = cs[p][H]
    imp = end - start
    if imp <= 0:
        return None
    retrace = (end - cs[k][C]) / imp
    if p == k or retrace < 0.236:
        phase = "IMPULSO"
    elif retrace < 0.5:
        phase = "PULLBACK"
    elif retrace <= 0.618:
        phase = "ZONA"
    elif retrace <= 0.786:
        phase = "PROFUNDO"
    else:
        phase = "INVALIDADO"
    vi = sum(c[V] for c in cs[b:p + 1]) / (p - b + 1)
    vr = sum(c[V] for c in cs[p + 1:k + 1]) / (k - p) if k > p else 0.0
    return Setup("LONG", phase, start, end, retrace, cs[b][T], cs[b][V] / vma[b],
                 vr / vi if vi > 0 else 1.0, b, p)


def _to_short(s):
    s.direction, s.start, s.end = "SHORT", -s.start, -s.end
    return s


def active_setup(candles, window=60, vol_mult=1.0, grace=0):
    """Setup ativo do tempo gráfico: o último rompimento confirmado em qualquer sentido (ou None)."""
    if len(candles) < 30:
        return None
    found = []
    for space, short in ((candles, False), (mirror(candles), True)):
        closes = [c[C] for c in space]
        s21, vma = sma(closes, 21), sma([c[V] for c in space], 20)
        b = _breakout(space, s21, vma, window, vol_mult, grace)
        if b is not None:
            found.append((b, space, s21, vma, short))
    if not found:
        return None
    b, space, s21, vma, short = max(found, key=lambda x: x[0])
    s = _setup_long(space, b, s21, vma)
    return _to_short(s) if (s and short) else s


# ------------------------------------------------------------------ sinal

@dataclass
class Signal:
    direction: str
    entry: float
    stop: float
    tps: list
    last_price: float
    candle_time_ms: int
    setup: str = "BRUNO"
    score: int = 0
    details: dict = field(default_factory=dict)

    @property
    def order_type(self):
        return "BUY LIMIT" if self.direction == "LONG" else "SELL LIMIT"

    @property
    def fill_side(self):
        return "below" if self.direction == "LONG" else "above"

    @property
    def risk(self):
        return abs(self.entry - self.stop)

    def rr(self, tp):
        return abs(tp - self.entry) / self.risk if self.risk else 0.0


def _why_no_setup(c30, cfg):
    """Por que não há setup ativo no 30m: procura o último cruzamento da SMA 21 e mede o volume."""
    best = None
    for space, side in ((c30, "LONG"), (mirror(c30), "SHORT")):
        s21 = sma([c[C] for c in space], 21)
        vma = sma([c[V] for c in space], 20)
        k = len(space) - 1
        for b in range(k, max(k - cfg.trigger_window, 21), -1):
            if None in (s21[b], s21[b - 1]) or not vma[b]:
                continue
            if space[b][C] > s21[b] and space[b - 1][C] <= s21[b - 1]:
                if best is None or b > best[0]:
                    conf = None
                    if b + 1 <= k and vma[b + 1]:
                        conf = (space[b + 1][C] > s21[b + 1], space[b + 1][V] / vma[b + 1])
                    best = (b, side, space[b][V] / vma[b], conf, k - b)
                break
    if best is None:
        return f"sem cruzamento da SMA 21 nas últimas {cfg.trigger_window} velas de 30m"
    b, side, vb, conf, ago = best
    txt = f"último cruzamento da SMA 21: {side} há {ago} vela(s)"
    if vb < cfg.vol_mult:
        return txt + f", volume do rompimento {vb:.2f}× a linha azul (precisa ≥ {cfg.vol_mult:g}×)"
    if conf is None:
        return txt + ", aguardando a vela de confirmação"
    closed_ok, vc = conf
    if not closed_ok:
        return txt + ", a vela seguinte não fechou além da SMA 21"
    if vc < cfg.vol_mult:
        return txt + f", confirmação com volume {vc:.2f}× a linha azul (precisa ≥ {cfg.vol_mult:g}×)"
    return txt + ", mas já fora da janela ou superado por outro rompimento"


def trigger(c30, cfg, why=None):
    """Gatilho no 30m: setup ativo confirmado, pullback começando com volume secando e a zona ainda
    não alcançada. Devolve (Setup, entrada, stop, fib da entrada) ou None."""
    note = why.append if why is not None else (lambda _: None)
    s = active_setup(c30, cfg.trigger_window, cfg.vol_mult, cfg.breakout_grace)
    if s is None:
        if why is not None:
            note(_why_no_setup(c30, cfg))
        return None
    tag = f"{s.direction} (recuo {s.retrace:.2f})"
    if s.phase not in ("PULLBACK", "IMPULSO"):
        note(f"{tag}: preço já na fase {s.phase} (a zona foi alcançada antes do volume secar)")
        return None
    short = s.direction == "SHORT"
    cs = mirror(c30) if short else c30
    k = len(cs) - 1
    if k - s.p < 1 or s.retrace < cfg.min_retrace:
        note(f"{tag}: ainda em impulso, o recuo não começou (mín. {cfg.min_retrace:g})")
        return None  # o topo ainda não está definido
    closes = [c[C] for c in cs]
    vma = sma([c[V] for c in cs], 20)
    a = atr(cs)[k]
    if not a or vma[k] is None:
        note(f"{tag}: dados insuficientes")
        return None
    novo = []  # regras de 04/12 usadas neste sinal (o relatório compara com as clássicas)
    if not (cs[s.b][V] >= cfg.vol_mult * vma[s.b] and cs[s.b + 1][V] >= cfg.vol_mult * vma[s.b + 1]):
        novo.append("rompimento com volume atrasado")
    if s.vol_ratio > cfg.dry_max:
        # Regra de 04/12 (pullback_volume): a média do recuo pode passar da média do impulso, que fica diluída
        # quando o rompimento foi lento e o volume só veio depois. As travas por vela (abaixo) continuam.
        if not cfg.pullback_volume:
            note(f"{tag}: volume médio do recuo {s.vol_ratio:.2f}× o do impulso (máx. {cfg.dry_max:g})")
            return None
        novo.append("pullback com volume")
    s.novo = novo
    if cs[k][V] >= vma[k]:
        note(f"{tag}: última vela com volume {cs[k][V] / vma[k]:.2f}× a linha azul (precisa ficar abaixo)")
        return None  # volume do pullback não está secando
    pull = range(s.p + 1, k + 1)
    # Correção de verdade: nenhuma vela do pullback com volume na linha azul ou acima, e a maior delas bem
    # menor que a maior do impulso. Volume forte na volta é virada, não pullback (a média engana quando a
    # vela do rompimento é enorme).
    strong = [cs[i][V] / vma[i] for i in pull if vma[i] is None or cs[i][V] >= vma[i]]
    if strong:
        note(f"{tag}: vela do recuo com volume {max(strong):.2f}× a linha azul (virada, não pullback)")
        return None
    peak = max(cs[i][V] for i in pull) / max(c[V] for c in cs[s.b:s.p + 1])
    if peak >= cfg.pull_peak_max:
        note(f"{tag}: maior vela do recuo {peak:.2f}× a maior do impulso (máx. {cfg.pull_peak_max:g})")
        return None
    start, end = (-s.start, -s.end) if short else (s.start, s.end)
    lvl = lambda r: end - r * (end - start)
    fib = 0.5 if s.vol_ratio <= cfg.dry_strong else 0.618
    entry = lvl(fib)
    if min(c[L] for c in cs[s.p + 1:]) <= entry or closes[k] <= entry:
        note(f"{tag}: o preço já tocou o {fib:g} antes do alerta (entrada perdida)")
        return None  # a zona já foi tocada: perdeu a entrada
    # Stop técnico abaixo do fundo do rompimento (0% da Fibo), onde está a liquidez que o mercado varre;
    # o 0,786 fica no meio do caminho e costuma ser buscado antes da virada.
    stop = start - cfg.stop_buffer_atr * a
    risk = entry - stop
    if risk <= 0 or not (cfg.min_stop_pct <= risk / abs(entry) * 100 <= cfg.max_stop_pct):
        note(f"{tag}: stop de {risk / abs(entry) * 100:.2f}% fora da faixa {cfg.min_stop_pct:g}–{cfg.max_stop_pct:g}%")
        return None
    if short:
        entry, stop = -entry, -stop
    return s, entry, stop, fib


def pick_target(htf, direction, entry, risk, start, end, min_rr):
    """Primeiro alvo estrutural que paga pelo menos min_rr: topos do 2h, depois do 4h (sempre além do topo
    do impulso do 30m, que o preço já passou), depois as extensões 1,272 e 1,618 do impulso.

    Na venda, os fundos. Devolve (preço, rótulo) ou None.
    """
    short = direction == "SHORT"
    sp = (lambda x: -x) if short else (lambda x: x)
    e, top, base = sp(entry), sp(end), sp(start)
    word = "fundo" if short else "topo"
    levels = []
    for tf in ("2h", "4h"):
        cs = htf.get(tf)
        if cs:
            space = mirror(cs) if short else cs
            levels += [(x, f"{word} do {tf}") for x in sorted(x for x in swing_highs(space) if x > top and x > e)]
    imp = top - base
    levels += [(base + 1.272 * imp, "extensão 1,272 do impulso"), (base + 1.618 * imp, "extensão 1,618 do impulso")]
    for level, label in levels:
        if (level - e) / risk >= min_rr:
            return sp(level), label
    return None


def build_signal(c30, htf, cfg, why=None):
    """Monta o sinal a partir do gatilho do 30m e dos tempos maiores.

    htf: {"2h": velas, "4h": velas, "1d": velas} (o 2h é obrigatório: dá o alvo).
    """
    note = why.append if why is not None else (lambda _: None)
    trig = trigger(c30, cfg, why)
    if trig is None:
        return None
    if not htf.get("2h"):
        note("sem velas de 2h")
        return None
    s30, entry, stop, fib = trig
    direction = s30.direction
    sign = 1 if direction == "LONG" else -1
    risk = abs(entry - stop)
    picked = pick_target(htf, direction, entry, risk, s30.start, s30.end, cfg.min_rr)
    if picked is None:
        note(f"{direction}: nenhum topo/fundo do 2h/4h nem extensão paga {cfg.min_rr:g}R "
             f"(stop de {risk / abs(entry) * 100:.2f}%)")
        return None
    target, label = picked

    frames = {tf: active_setup(htf[tf], cfg.htf_window, cfg.vol_mult, cfg.breakout_grace) if htf.get(tf) else None
              for tf in ("2h", "4h", "1d")}
    score, notes = 50, []
    for tf in ("2h", "4h"):
        f = frames[tf]
        if f is None:
            continue
        if f.direction == direction:
            if f.phase == "INVALIDADO":
                note(f"{direction}: o {tf} deste lado está invalidado")
                return None  # o tempo maior deste lado já falhou
            score += 15
            if f.phase in ("ZONA", "PROFUNDO"):
                score += 10  # fim do pullback do tempo maior: a melhor entrada
                notes.append(f"{tf} na zona de ouro")
        else:
            # Operação dentro do movimento contrário do tempo maior: só até a zona de ouro dele.
            if f.phase in ("PULLBACK", "IMPULSO"):
                zone = f.level(0.5)
                if sign * (zone - entry) > 0 and sign * (target - zone) > 0:
                    target, label = zone, f"zona de ouro do {tf} (0,5)"
            score += 5 if f.phase == "PULLBACK" else (-15 if f.phase == "IMPULSO" else -5)
    d = frames["1d"]
    if d is not None and d.phase != "INVALIDADO":
        score += 5 if d.direction == direction else -5

    if sign * (target - entry) <= 0:
        note(f"{direction}: alvo do lado errado da entrada")
        return None
    rr = abs(target - entry) / risk
    if rr < cfg.min_rr:
        note(f"{direction}: alvo ({label}) paga só {rr:.2f}R (mín. {cfg.min_rr:g})")
        return None
    if s30.vol_ratio <= cfg.dry_strong:
        score += 5
    if s30.vol_break >= 1.5:
        score += 5
    if rr >= 2.5:
        score += 5
    st = {tf: pivot_supertrend(cs)[-1] if cs else 0
          for tf, cs in (("30m", c30), ("2h", htf.get("2h")), ("4h", htf.get("4h")), ("1d", htf.get("1d")))}
    signal = Signal(direction, entry, stop, [target], c30[-1][C], c30[-1][T], score=score)
    signal.details = {"fib": fib, "start": s30.start, "end": s30.end, "vol_break": s30.vol_break,
                      "vol_ratio": s30.vol_ratio, "breakout_ms": s30.breakout_ms, "novo": s30.novo, "target_label": label,
                      "frames": {tf: (f.direction, f.phase) if f else None for tf, f in frames.items()},
                      "st": st, "notes": notes}
    return signal


# ------------------------------------------------------------------ tamanho e nota

def suggested_leverage(signal, cap):
    """Alavancagem em que a liquidação (isolada) fica bem além do stop.

    Na margem isolada a liquidação vem a ~100/alav % da entrada, menos a margem de
    manutenção (que em moedas pequenas é alta). Exige a liquidação a pelo menos o
    dobro da distância do stop, mais 1% de folga.
    """
    stop_pct = signal.risk / signal.entry * 100
    return int(max(1, min(cap, 100 // (2 * stop_pct + 1))))


def position_plan(signal, risk_usdt, leverage):
    """Tamanho da posição para perder exatamente risk_usdt no stop (sem taxas)."""
    size = risk_usdt * signal.entry / signal.risk
    return {"size_usdt": size, "qty": size / signal.entry, "margin": size / leverage}


def add_liquidity_score(signal, quote_volume):
    if quote_volume >= 100_000_000:
        signal.score += 5
    elif quote_volume >= 30_000_000:
        signal.score += 3
    signal.score = int(max(0, min(100, signal.score)))


def contrary_break(c30, direction):
    """A última vela de 30m rompeu a SMA 21 contra a operação, com volume na linha azul?"""
    cs = mirror(c30) if direction == "SHORT" else c30
    if len(cs) < 22:
        return False
    s21 = sma([c[C] for c in cs], 21)
    vma = sma([c[V] for c in cs], 20)
    k = len(cs) - 1
    if None in (s21[k], s21[k - 1], vma[k]):
        return False
    return cs[k][C] < s21[k] and cs[k - 1][C] >= s21[k - 1] and cs[k][V] >= vma[k]


# ======================================================================
# ST200: ESTRATÉGIA
# ======================================================================
# Estratégia do SuperTrend 200 (dica do Daniel): a SuperTrend comprimindo contra a SMA 200.
#
# Para o long (o short é o espelho, com o gráfico de preços trocados de sinal):
#
#   1. COMPRESSÃO: preço abaixo da SMA 200, que cai. A Pivot SuperTrend (1-2-10) vira várias vezes
#      ("tuf, tuf, tuf"), o preço não perde o fundo (fundos subindo) e as linhas da trend vão subindo
#      em direção à 200.
#   2. ENCOSTOU: a "cabecinha" da trend de venda chega na 200 -> long de antecipação ("entre long, espera").
#   3. EXPLOSÃO: o preço cruza a 200 com volume ("lapada").
#   4. PULLBACK: volta perto da 200 sem perdê-la, com a trend em compra, e a SMA 8 vira para cima ->
#      entrada. Com a trend acima da 200, fica na operação mesmo nos pullbacks.
#
# Saída antecipada: depois de ficar acima da 200, se o preço fechar de volta abaixo dela com a trend em
# venda, o setup virou.


# ------------------------------------------------------------------ indicadores


def supertrend(candles, pp=1, factor=2.0, period=10):
    """Pivot Point SuperTrend (1-2-10) como no TradingView.

    Devolve (trend, linha): trend +1/-1; linha = suporte (em compra) ou resistência (em venda).
    """
    n = len(candles)
    if n < period + 2 * pp + 3:
        return [0] * n, [None] * n
    h = [c[H] for c in candles]
    lo = [c[L] for c in candles]
    cl = [c[C] for c in candles]
    tr = [h[0] - lo[0]] + [max(h[i] - lo[i], abs(h[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])) for i in range(1, n)]
    a = [None] * n
    a[period - 1] = sum(tr[:period]) / period
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    center = None
    tup, tdn, trend = [None] * n, [None] * n, [1] * n
    for i in range(n):
        j = i - pp
        last = None
        if j - pp >= 0:
            wh, wl = h[j - pp:i + 1], lo[j - pp:i + 1]
            if h[j] == max(wh) and wh.count(h[j]) == 1:
                last = h[j]
            elif lo[j] == min(wl) and wl.count(lo[j]) == 1:
                last = lo[j]
        if last is not None:
            center = last if center is None else (center * 2 + last) / 3
        up = center - factor * a[i] if center is not None and a[i] is not None else None
        dn = center + factor * a[i] if center is not None and a[i] is not None else None
        if i == 0:
            tup[i], tdn[i] = up, dn
            continue
        tup[i] = max(up, tup[i - 1]) if (up is not None and tup[i - 1] is not None and cl[i - 1] > tup[i - 1]) else up
        tdn[i] = min(dn, tdn[i - 1]) if (dn is not None and tdn[i - 1] is not None and cl[i - 1] < tdn[i - 1]) else dn
        if tdn[i - 1] is not None and cl[i] > tdn[i - 1]:
            trend[i] = 1
        elif tup[i - 1] is not None and cl[i] < tup[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    line = [tup[i] if trend[i] == 1 else tdn[i] for i in range(n)]
    return trend, line


# ------------------------------------------------------------------ sinal

@dataclass
class StSignal:
    direction: str
    stage: str              # COMPRESSAO | ENCOSTOU | EXPLOSAO | PULLBACK
    episode: int            # identifica o episódio (para não repetir o aviso)
    entry: float = 0.0
    stop: float = 0.0
    tps: list = field(default_factory=list)
    candle_time_ms: int = 0
    details: dict = field(default_factory=dict)

    @property
    def has_plan(self):
        return bool(self.tps)

    @property
    def risk(self):
        return abs(self.entry - self.stop)

    def rr(self, tp):
        return abs(tp - self.entry) / self.risk if self.risk else 0.0

    @property
    def order_type(self):
        side = "BUY" if self.direction == "LONG" else "SELL"
        return f"{side} {'ANTECIPAÇÃO' if self.stage == 'ENCOSTOU' else 'PULLBACK'}"


def _segments(trend, start, end):
    """Trechos consecutivos com a mesma direção da trend entre start e end (inclusive)."""
    segs, i = [], start
    while i <= end:
        j = i
        while j + 1 <= end and trend[j + 1] == trend[i]:
            j += 1
        segs.append((trend[i], i, j))
        i = j + 1
    return segs


def _st_long(cs, cfg):
    """Análise no espaço de compra. Devolve StSignal (preços no espaço de compra) ou None."""
    n = len(cs)
    if n < 220:
        return None
    k = n - 1
    cl = [c[C] for c in cs]
    s200, s8 = sma(cl, 200), sma(cl, 8)
    vma = sma([c[V] for c in cs], 20)
    a = atr(cs)[k]
    trend, line = supertrend(cs)
    if None in (s200[k], s200[k - cfg.slope_n], s8[k], s8[k - 1], s8[k - 2], vma[k]) or not a:
        return None

    # ---------------- 3 e 4: explosão recente (cruzou a 200 com volume depois de uma compressão)
    cross = None
    for x in range(k, max(k - cfg.pull_window, 201), -1):
        if s200[x] is None or s200[x - 1] is None or vma[x] is None:
            continue
        if cl[x] > s200[x] and cl[x - 1] <= s200[x - 1] and cs[x][V] >= cfg.vol_mult * vma[x]:
            cross = x
            break
    if cross is not None and cross < k and min(cl[cross + 1:k + 1]) < s200[k] - cfg.pierce * a:
        cross = None  # cruzou e perdeu a 200: foi só o primeiro toque, não a explosão
    if cross is not None:
        before = _segments(trend, max(0, cross - cfg.window), cross - 1)
        if len(before) - 1 >= cfg.min_flips:
            floor = min(c[L] for c in cs[max(0, cross - cfg.window):cross])
            if cross == k:
                return StSignal("LONG", "EXPLOSAO", cs[cross][T], candle_time_ms=cs[k][T],
                              details={"s200": s200[k], "floor": floor, "vol": cs[k][V] / vma[k],
                                       "flips": len(before) - 1})
            after = cs[cross + 1:k + 1]
            top = max(c[H] for c in cs[cross:k + 1])
            pull_low = min(c[L] for c in after)
            touched = pull_low <= s200[k] + cfg.pull_touch * a
            # "Dobra a branca": fecha de volta acima da SMA 8 ou a SMA 8 acaba de virar para cima.
            turning = cl[k] > s8[k] and (cl[k - 1] <= s8[k - 1] or (s8[k] > s8[k - 1] and s8[k - 1] <= s8[k - 2]))
            if touched and turning and trend[k] == 1 and cl[k] > s200[k]:
                entry = cl[k]
                stop = min(pull_low, line[k] if line[k] is not None else pull_low) - cfg.stop_buffer_atr * a
                stop = min(stop, entry - cfg.stop_min_atr * a)
                tp = floor + 1.618 * (top - floor)
                sig = StSignal("LONG", "PULLBACK", cs[cross][T], entry, stop, [tp], cs[k][T],
                             {"s200": s200[k], "floor": floor, "top": top, "pull_low": pull_low,
                              "flips": len(before) - 1, "target_label": "extensão 1,618 da explosão"})
                return sig if _plan_ok(sig, cfg) else None
            return None

    # ---------------- 1 e 2: compressão abaixo da 200 que cai
    if not (cl[k] < s200[k] and s200[k] < s200[k - cfg.slope_n]):
        return None
    segs = _segments(trend, k - cfg.window + 1, k)
    flips = len(segs) - 1
    if flips < cfg.min_flips:
        return None
    floors = [(min(c[L] for c in cs[i:j + 1]), i) for d, i, j in segs if d == -1]
    if len(floors) < 2 or not all(b[0] > a_[0] for a_, b in zip(floors[-3:], floors[-3:][1:])):
        return None  # o preço perdeu um fundo: não é compressão
    sells = [(d, i, j) for d, i, j in segs if d == -1]
    head = line[k] if trend[k] == -1 else line[sells[-1][2]]
    if head is None:
        return None
    gap = (s200[k] - head) / a
    # Último fundo confirmado: se a trend ainda está em venda, o fundo atual está se formando.
    floor = floors[-2][0] if trend[k] == -1 else floors[-1][0]
    details = {"s200": s200[k], "head": head, "gap": gap, "floor": floor, "flips": flips}
    # Episódio = início da sequência de fundos subindo: fica igual enquanto a mesma compressão continua.
    run = len(floors) - 1
    while run > 0 and floors[run][0] > floors[run - 1][0]:
        run -= 1
    episode = cs[floors[run][1]][T]
    if gap <= cfg.touch_gap:
        if not cfg.anticipation_entries:
            return StSignal("LONG", "ENCOSTOU", episode, candle_time_ms=cs[k][T], details=details)
        entry = cl[k]
        stop = min(floor - cfg.stop_buffer_atr * a, entry - cfg.stop_min_atr * a)
        tp = s200[k] + (s200[k] - floor)
        sig = StSignal("LONG", "ENCOSTOU", episode, entry, stop, [tp], cs[k][T],
                     dict(details, target_label="altura da compressão projetada acima da 200"))
        return sig if _plan_ok(sig, cfg) else StSignal("LONG", "ENCOSTOU", episode, candle_time_ms=cs[k][T],
                                                     details=details)
    if gap <= cfg.compress_gap:
        return StSignal("LONG", "COMPRESSAO", episode, candle_time_ms=cs[k][T], details=details)
    return None


def _plan_ok(sig, cfg):
    risk = sig.entry - sig.stop
    if risk <= 0 or not (cfg.min_stop_pct <= risk / abs(sig.entry) * 100 <= cfg.max_stop_pct):
        return False
    return sig.tps[0] > sig.entry and sig.rr(sig.tps[0]) >= cfg.min_rr


def _st_to_short(sig):
    sig.direction = "SHORT"
    sig.entry, sig.stop = -sig.entry, -sig.stop
    sig.tps = [-t for t in sig.tps]
    for key in ("s200", "head", "floor", "top", "pull_low"):
        if key in sig.details:
            sig.details[key] = -sig.details[key]
    if "target_label" in sig.details:
        sig.details["target_label"] = sig.details["target_label"].replace("acima da 200", "abaixo da 200")
    return sig


def st_analyze(candles, cfg):
    """Sinais (compra e venda) da última vela fechada."""
    out = []
    s = _st_long(candles, cfg)
    if s:
        out.append(s)
    s = _st_long(mirror(candles), cfg)
    if s:
        out.append(_st_to_short(s))
    return out


def lost_200(candles, direction, cfg):
    """O setup virou? Fechou do outro lado da 200 (além da folga) com a trend contra."""
    cs = mirror(candles) if direction == "SHORT" else candles
    if len(cs) < 201:
        return False
    cl = [c[C] for c in cs]
    s200 = sma(cl, 200)
    a = atr(cs)[-1]
    trend, _ = supertrend(cs)
    return bool(a) and cl[-1] < s200[-1] - cfg.pierce * a and trend[-1] == -1


def above_200(candles, direction):
    cs = mirror(candles) if direction == "SHORT" else candles
    cl = [c[C] for c in cs]
    s200 = sma(cl, 200)
    return s200[-1] is not None and cl[-1] > s200[-1]


# ------------------------------------------------------------------ tamanho


# ======================================================================
# SNIPER: ACOMPANHAMENTO
# ======================================================================
# Persistência do estado e acompanhamento das ordens planejadas (execução, TPs, stop).
log = logging.getLogger("robo_sniper.tracker")
T, O, H, L, C, V = range(6)
KEEP_CLOSED_MS = 15 * 86_400_000  # o relatório semanal precisa dos últimos 7 dias


class State:
    def __init__(self, path):
        self.path = path
        self.data = {"trades": {}, "summaries": [], "plans": [], "reports": []}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                log.error("state.json ilegível (%s); começando do zero", exc)

    @property
    def trades(self):
        return self.data["trades"]

    def open_trades(self):
        return [t for t in self.trades.values() if t["status"] != "ENCERRADO"]

    def session_trades(self, session_key):
        return sorted((t for t in self.trades.values() if t["session"] == session_key), key=lambda t: t["created_ms"])

    def add(self, trade):
        self.trades[trade["id"]] = trade

    def save(self):
        now = time.time() * 1000
        self.data["trades"] = {k: t for k, t in self.trades.items()
                               if t["status"] != "ENCERRADO" or now - t["created_ms"] < KEEP_CLOSED_MS}
        self.data["summaries"] = self.data["summaries"][-30:]
        self.data["plans"] = self.data.get("plans", [])[-30:]
        self.data["reports"] = self.data.get("reports", [])[-30:]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def new_trade(market, signal, session_key, created_ms, session_start_ms, session_end_ms,
              risk_usdt=0.0, checkpoint_ms=None):
    """checkpoint_ms: momento em que se registra o preço para comparar com "fechar ali" (fim da sessão)."""
    return {
        "id": f"{market.exchange}:{market.symbol}:{signal.direction}:{created_ms}",
        "session": session_key, "exchange": market.exchange, "symbol": market.symbol,
        "pair": market.pair, "base": market.base, "direction": signal.direction, "setup": signal.setup,
        "order_type": signal.order_type, "fill_side": signal.fill_side,
        "entry": signal.entry, "stop": signal.stop, "current_stop": signal.stop, "tps": signal.tps,
        "score": signal.score, "created_ms": created_ms, "session_start_ms": session_start_ms,
        "valid_until_ms": session_end_ms, "early_fill": False, "risk_usdt": risk_usdt,
        "checkpoint_ms": checkpoint_ms,
        "status": "PENDENTE", "result": None, "tp_hits": 0, "filled_ms": None, "last_candle_ms": -1,
    }


def _close(trade, result, exit_price=None):
    trade["status"] = "ENCERRADO"
    trade["result"] = result
    trade["exit_price"] = exit_price


def advance(trade, candles, track_hours, move_stop_to_entry=True):
    """Processa velas de 15m fechadas novas e devolve eventos [(evento, preço, ts_ms)].

    A ordem pode executar desde o envio do plano (se o usuário já a deixou na
    corretora) até o fim da sessão. Quando a mesma vela toca stop e alvo,
    assume o stop (postura conservadora).
    """
    events = []
    long = trade["direction"] == "LONG"
    for c in candles:
        if c[T] < trade["created_ms"] or c[T] <= trade["last_candle_ms"]:
            continue
        trade["last_candle_ms"] = c[T]
        close_ts = c[T] + INTERVAL_MS
        checkpoint = trade.get("checkpoint_ms")
        if checkpoint and c[T] >= checkpoint and trade["status"] == "ATIVO" and "checkpoint" not in trade:
            trade["checkpoint"] = {"price": c[O], "tp_hits": trade["tp_hits"]}

        if trade["status"] == "PENDENTE":
            if c[T] >= trade["valid_until_ms"]:
                _close(trade, "EXPIRADO")
                events.append(("EXPIRADO", None, c[T]))
                break
            # Folga para a diferença de preço entre corretoras (o alerta é da OKX; a ordem pode estar na MEXC).
            tol = trade.get("fill_tolerance", 0.0) * trade["entry"]
            if not (c[L] <= trade["entry"] + tol if trade["fill_side"] == "below" else c[H] >= trade["entry"] - tol):
                cancel = trade.get("cancel_level")
                if cancel is not None and (c[H] > cancel if long else c[L] < cancel):
                    _close(trade, "EXPIRADO")  # o preço retomou sem voltar à zona
                    events.append(("RETOMOU", cancel, close_ts))
                    break
                continue
            trade["status"] = "ATIVO"
            trade["filled_ms"] = c[T]
            trade["early_fill"] = c[T] < trade["session_start_ms"]
            events.append(("ENTRADA", trade["entry"], close_ts))
            if c[L] <= trade["stop"] if long else c[H] >= trade["stop"]:
                _close(trade, "STOP", trade["stop"])
                events.append(("STOP", trade["stop"], close_ts))
                break
            continue

        stop = trade["current_stop"]
        if c[L] <= stop if long else c[H] >= stop:
            breakeven = trade["tp_hits"] > 0 and stop == trade["entry"]
            _close(trade, "BREAKEVEN" if breakeven else "STOP", stop)
            events.append(("BREAKEVEN" if breakeven else "STOP", stop, close_ts))
            break
        while trade["tp_hits"] < len(trade["tps"]):
            tp = trade["tps"][trade["tp_hits"]]
            if not (c[H] >= tp if long else c[L] <= tp):
                break
            trade["tp_hits"] += 1
            events.append(("TP", tp, close_ts))
            if trade["tp_hits"] == 1 and move_stop_to_entry:
                trade["current_stop"] = trade["entry"]
        if trade["tp_hits"] == len(trade["tps"]):
            _close(trade, f"TP{trade['tp_hits']}", trade["tps"][-1])
            break
        arm = trade.get("arm_level")
        if arm is not None and not trade.get("armed_ms") and (c[C] > arm if long else c[C] < arm):
            trade["armed_ms"] = close_ts  # passou do topo do impulso: vale a saída no rompimento contrário
        if close_ts >= trade["filled_ms"] + track_hours * 3_600_000:
            _close(trade, "TEMPO", c[C])
            events.append(("TEMPO", c[C], close_ts))
            break
    return events


def exit_on_contrary(trade, c30):
    """Saída no rompimento contrário (regra 4 do Bruno), depois que o preço passou do topo do impulso.

    c30: velas de 30m fechadas. Devolve [("SAIDA", preço, ts)] ou [].
    """
    if trade["status"] != "ATIVO" or not trade.get("armed_ms") or len(c30) < 22:
        return []
    last = c30[-1]
    close_ts = last[T] + 2 * INTERVAL_MS
    if close_ts <= max(trade["armed_ms"], trade.get("exit_checked_ms", 0)):
        return []
    trade["exit_checked_ms"] = close_ts
    if not contrary_break(c30, trade["direction"]):
        return []
    _close(trade, "SAIDA", last[C])
    return [("SAIDA", last[C], close_ts)]


def new_shadow(trade, exit_ms, track_hours):
    """Depois de uma saída antecipada, segue o preço para saber o que teria acontecido segurando."""
    sign = 1 if trade["direction"] == "LONG" else -1
    risk = abs(trade["entry"] - trade["stop"])
    exit_r = sign * (trade["exit_price"] - trade["entry"]) / risk if risk else 0.0
    return {"id": trade["id"], "exchange": trade["exchange"], "symbol": trade["symbol"], "pair": trade["pair"],
            "direction": trade["direction"], "entry": trade["entry"], "stop": trade["current_stop"],
            "tp": trade["tps"][-1], "risk": risk, "exit_r": exit_r, "created_ms": trade["created_ms"],
            "from_ms": exit_ms, "until_ms": exit_ms + track_hours * 3_600_000, "result": None, "held_r": None}


def advance_shadow(sh, candles):
    """SALVOU (o stop viria primeiro), TIROU_CEDO (o alvo viria primeiro) ou SEM_DESFECHO (prazo acabou)."""
    if sh["result"] or not sh["risk"]:
        return
    long = sh["direction"] == "LONG"
    sign = 1 if long else -1
    for c in candles:
        if c[T] < sh["from_ms"]:
            continue
        if c[L] <= sh["stop"] if long else c[H] >= sh["stop"]:
            sh["result"], sh["held_r"] = "SALVOU", sign * (sh["stop"] - sh["entry"]) / sh["risk"]
            return
        if c[H] >= sh["tp"] if long else c[L] <= sh["tp"]:
            sh["result"], sh["held_r"] = "TIROU_CEDO", sign * (sh["tp"] - sh["entry"]) / sh["risk"]
            return
        if c[T] >= sh["until_ms"]:
            sh["result"], sh["held_r"] = "SEM_DESFECHO", sign * (c[C] - sh["entry"]) / sh["risk"]
            return


# ------------------------------------------------------------------ volume de clímax (aviso de saída, 05/12)
CLIMAX_VOL = 2.5    # volume da vela >= 2,5x a média das últimas 20 (linha azul)
CLIMAX_LOOK = 20    # e a vela faz o fundo (operação vendida) ou o topo (comprada) das últimas 20 velas


def climax_against(candles, direction, mult=CLIMAX_VOL, look=CLIMAX_LOOK):
    """Volume de clímax contra a operação na última vela fechada (dica do Daniel, 05/12).

    Vendido: a vela faz o menor fundo das últimas `look` velas, com volume >= mult x a média de 20, e fecha na
    metade de cima (compradores entrando no fundo). Comprado: o espelho (topo, vendedores, fecha na metade de baixo).
    """
    if len(candles) < look + 1:
        return False
    c = candles[-1]
    avg = sum(x[5] for x in candles[-20:]) / min(20, len(candles))
    rng = c[2] - c[3]
    if avg <= 0 or rng <= 0 or c[5] < mult * avg:
        return False
    prev = candles[-1 - look:-1]
    if direction == "SHORT":
        return c[3] <= min(x[3] for x in prev) and (c[4] - c[3]) / rng >= 0.5
    return c[2] >= max(x[2] for x in prev) and (c[2] - c[4]) / rng >= 0.5


def climax_check(trade, candles, interval_ms):
    """Confere o clímax uma vez por vela fechada, só com a operação executada e no lucro.

    Só avisa: grava no trade o preço e o R do aviso (o relatório compara "sair no aviso" x a gestão do robô) e
    devolve [("CLIMAX", preço, fechamento)] ou []. Não muda stop, alvo nem o resultado da operação.
    """
    if trade.get("status") != "ATIVO" or trade.get("climax_ms") or not candles:
        return []
    c = candles[-1]
    if c[0] <= trade.get("climax_seen", -1) or c[0] + interval_ms <= (trade.get("filled_ms") or 0):
        return []
    trade["climax_seen"] = c[0]
    sign = 1 if trade["direction"] == "LONG" else -1
    risk = abs(trade["entry"] - trade["stop"])
    if not risk or sign * (c[4] - trade["entry"]) <= 0 or not climax_against(candles, trade["direction"]):
        return []
    trade["climax_ms"] = c[0] + interval_ms
    trade["climax_px"] = c[4]
    trade["climax_r"] = round(sign * (c[4] - trade["entry"]) / risk, 3)
    return [("CLIMAX", c[4], c[0] + interval_ms)]


def climax_watch(exchange, trade, now, tf, interval_ms, title, send):
    """Busca as velas do tempo do aviso só quando fecha uma vela nova e manda o aviso, se houver."""
    if trade.get("status") != "ATIVO" or trade.get("climax_ms"):
        return
    if trade.get("climax_seen", -1) >= now - now % interval_ms - interval_ms:
        return  # a última vela fechada já foi conferida
    try:
        rows = closed_only(exchange.candles(trade["symbol"], 40, tf), now, interval_ms)
    except Exception as exc:
        log.warning("%s %s: sem velas de %s para o aviso de clímax (%s)", trade["exchange"], trade["symbol"], tf, exc)
        return
    for _, level, _ in climax_check(trade, rows, interval_ms):
        send(climax_message(title, trade, level, tf))


def climax_message(title, trade, level, tf):
    e = trade["entry"]
    long = trade["direction"] == "LONG"
    who = "vendedores no topo" if long else "compradores no fundo"
    return (f"{title} • #{html.escape(trade['pair'])} {trade['direction']} ({trade['exchange']})\n"
            f"🌋 <b>Volume de clímax contra no {tf}</b>: {who} (volume ≥ {CLIMAX_VOL:g}× a média)\n".replace(".", ",")
            + f"Preço <code>{price(level, e)}</code> ({pct(level, e):+.2f}% • {trade['climax_r']:+.1f}R a favor)\n"
            "Considere realizar o lucro ou proteger com o stop.\n"
            "<i>Só aviso: o robô segue a gestão normal e o relatório compara as duas saídas.</i>")


def climax_lines(trades):
    """Relatório: operações encerradas que tiveram o aviso de clímax — R saindo no aviso x R da gestão."""
    rows = [(t["climax_r"], realized_r(t)) for t in trades if "climax_r" in t and t.get("status") == "ENCERRADO"]
    rows = [(a, b) for a, b in rows if b is not None]
    if not rows:
        return ""
    got, held = sum(a for a, _ in rows), sum(b for _, b in rows)
    better = sum(a > b for a, b in rows)
    return (f"🌋 <b>Volume de clímax contra</b>: {len(rows)} aviso(s) • saindo no aviso: {got:+.1f}R • "
            f"com a gestão do robô: {held:+.1f}R • o aviso foi melhor em {better} de {len(rows)}")


# ======================================================================
# ST200: ACOMPANHAMENTO
# ======================================================================
# Persistência do estado e acompanhamento das operações (entrada a mercado no alerta).
FIVE_MIN_MS = 5 * 60_000


def st_new_trade(market, tf, signal, session_key, created_ms, risk_usdt, track_hours):
    return {
        "id": f"{market.exchange}:{market.symbol}:{tf}:{signal.direction}:{signal.stage}:{signal.episode}",
        "session": session_key, "exchange": market.exchange, "symbol": market.symbol, "pair": market.pair,
        "base": market.base, "tf": tf, "direction": signal.direction, "stage": signal.stage,
        "order_type": signal.order_type, "entry": signal.entry, "stop": signal.stop, "current_stop": signal.stop,
        "tps": signal.tps, "score": 0, "created_ms": created_ms, "risk_usdt": risk_usdt,
        "valid_until_ms": created_ms, "until_ms": created_ms + track_hours * 3_600_000,
        "status": "ATIVO", "result": None, "tp_hits": 0, "filled_ms": created_ms, "last_candle_ms": -1,
        "armed": signal.stage == "PULLBACK",  # a saída antecipada vale depois que o preço está acima da 200
    }


def st_advance(trade, candles):
    """Velas de 5m fechadas novas: alvo, stop (o stop vence quando os dois batem na mesma vela) e prazo."""
    events = []
    long = trade["direction"] == "LONG"
    for c in candles:
        if c[T] < trade["created_ms"] or c[T] <= trade["last_candle_ms"]:
            continue
        trade["last_candle_ms"] = c[T]
        close_ts = c[T] + FIVE_MIN_MS
        stop = trade["current_stop"]
        if c[L] <= stop if long else c[H] >= stop:
            _close(trade, "STOP", stop)
            events.append(("STOP", stop, close_ts))
            break
        tp = trade["tps"][0]
        if c[H] >= tp if long else c[L] <= tp:
            trade["tp_hits"] = 1
            _close(trade, "TP1", tp)
            events.append(("TP", tp, close_ts))
            break
        if close_ts >= trade["until_ms"]:
            _close(trade, "TEMPO", c[C])
            events.append(("TEMPO", c[C], close_ts))
            break
    return events


def exit_on_flip(trade, tf_candles, lost, above):
    """Saída antecipada: depois de estar acima da 200, fechou de volta abaixo dela com a trend contra.

    lost/above: resultados de strategy.lost_200 / strategy.above_200 para a última vela do tempo gráfico.
    """
    if trade["status"] != "ATIVO" or not tf_candles:
        return []
    last = tf_candles[-1]
    if last[T] < trade["created_ms"] or last[T] <= trade.get("exit_checked_ms", -1):
        return []
    trade["exit_checked_ms"] = last[T]
    if not trade.get("armed"):
        if above:
            trade["armed"] = True
        return []
    if lost:
        _close(trade, "SAIDA", last[C])
        return [("SAIDA", last[C], last[T])]
    return []


# ======================================================================
# RELATÓRIO
# ======================================================================
# Relatório semanal de desempenho, calculado a partir das ordens acompanhadas.
#
# Resultado em R (1R = a perda no stop), na gestão: partes iguais da posição em
# cada TP e stop para a entrada depois do TP1. Ordens não executadas ficam fora da
# conta. O valor em USDT usa o risco que cada ordem tinha quando foi enviada.
WEEK_MS = 7 * 86_400_000
SCORE_BUCKETS = ((90, "90+"), (80, "80–89"), (70, "70–79"), (0, "abaixo de 70"))


def _parts(t):
    entry, risk = t["entry"], abs(t["entry"] - t["stop"])
    sign = 1 if t["direction"] == "LONG" else -1
    rr = [sign * (tp - entry) / risk for tp in t["tps"]]
    return entry, risk, sign, rr, 1 / len(rr)


def realized_r(t):
    """R de uma ordem executada e encerrada; None se não executou ou ainda está aberta."""
    if t["status"] != "ENCERRADO" or t.get("filled_ms") is None or abs(t["entry"] - t["stop"]) <= 0:
        return None
    entry, risk, sign, rr, part = _parts(t)
    hits = min(t["tp_hits"], len(rr))
    r = sum(rr[:hits]) * part
    remaining = 1 - hits * part
    if remaining > 1e-9:
        exit_price = t.get("exit_price")
        if exit_price is None:  # ordens anteriores ao registro do preço de saída
            exit_price = {"STOP": t.get("current_stop", t["stop"]), "BREAKEVEN": entry}.get(t["result"], entry)
        r += remaining * sign * (exit_price - entry) / risk
    return r


def r_closing_at_checkpoint(t):
    """R se a posição fosse encerrada no checkpoint (ex.: fim da sessão asiática)."""
    if t.get("filled_ms") is None or abs(t["entry"] - t["stop"]) <= 0:
        return None
    cp = t.get("checkpoint")
    if cp is None:
        return realized_r(t)  # encerrou antes do checkpoint: mesmo resultado
    entry, risk, sign, rr, part = _parts(t)
    hits = min(cp["tp_hits"], len(rr))
    return sum(rr[:hits]) * part + (1 - hits * part) * sign * (cp["price"] - entry) / risk


def score_bucket(score):
    return next(label for floor, label in SCORE_BUCKETS if score >= floor)


def _line(label, rs):
    wins = sum(r > 0 for r in rs)
    return f"{label}: {len(rs)} • acerto {wins / len(rs) * 100:.0f}% • {sum(rs):+.1f}R"


def coin_lines(closed, limit=4):
    """Resultado por moeda: todas se forem poucas; senão as melhores e as piores."""
    by_coin = {}
    for t, r in closed:
        by_coin.setdefault(t["pair"], []).append(r)
    ranked = sorted(by_coin.items(), key=lambda item: sum(item[1]), reverse=True)
    if not ranked:
        return []
    fmt = lambda pair, rs: f"{pair}: {len(rs)} • {sum(rs):+.1f}R"
    if len(ranked) <= 2 * limit:
        return ["", "<b>Por moeda</b>"] + [fmt(p, rs) for p, rs in ranked]
    return (["", "<b>Melhores moedas</b>"] + [fmt(p, rs) for p, rs in ranked[:limit]]
            + ["<b>Piores moedas</b>"] + [fmt(p, rs) for p, rs in ranked[-limit:]])


def weekly_report(trades, now_ms, title, risk_usdt, checkpoint_label=None):
    since = now_ms - WEEK_MS
    week = [t for t in trades if t["created_ms"] >= since]
    start = datetime.fromtimestamp(since / 1000, timezone.utc).strftime("%d/%m")
    end = datetime.fromtimestamp(now_ms / 1000, timezone.utc).strftime("%d/%m")
    head = f"📊 <b>{title}</b> — relatório semanal ({start} a {end})"
    if not week:
        return f"{head}\nNenhum sinal na semana."

    executed = [t for t in week if t.get("filled_ms") is not None]
    closed = [(t, realized_r(t)) for t in week]
    closed = [(t, r) for t, r in closed if r is not None]
    open_now = sum(t["status"] != "ENCERRADO" for t in executed)
    lines = [head, f"Sinais: {len(week)} • Executados: {len(executed)} • Encerrados: {len(closed)} • Abertos: {open_now}"]
    if not closed:
        lines.append("Ainda não há operações encerradas para medir.")
        return "\n".join(lines)

    rs = [r for _, r in closed]
    total = sum(rs)
    usdt = sum(r * (t.get("risk_usdt") or risk_usdt) for t, r in closed)
    lines += [
        f"✅ Acerto: {sum(r > 0 for r in rs) / len(rs) * 100:.0f}% • Resultado: <b>{total:+.1f}R</b>"
        + (f" ({usdt:+.2f} USDT)" if risk_usdt else ""),
        f"Média por operação: {total / len(rs):+.2f}R",
        "",
        "<b>Por score (Sniper)</b>",
    ]
    for _, label in SCORE_BUCKETS:
        bucket = [r for t, r in closed if t.get("score") and score_bucket(t["score"]) == label]
        if bucket:
            lines.append(_line(label, bucket))
    setups = sorted({t.get("order_type", t["direction"]) for t, _ in closed})
    lines += ["", "<b>Por tipo de ordem</b>"]
    for setup in setups:
        lines.append(_line(setup, [r for t, r in closed if t.get("order_type", t["direction"]) == setup]))
    lines += coin_lines(closed)
    if checkpoint_label:
        alt = [r for r in (r_closing_at_checkpoint(t) for t, _ in closed) if r is not None]
        if alt and abs(sum(alt) - total) > 0.05:  # com o fechamento no fim da sessão, os dois são iguais
            lines += ["", f"🔁 Fechando tudo {checkpoint_label}: {sum(alt):+.1f}R "
                          f"(acerto {sum(r > 0 for r in alt) / len(alt) * 100:.0f}%) contra {total:+.1f}R segurando"]
    lines += ["", "<i>Gestão simulada: partes iguais em cada TP e stop na entrada após o TP1; sem taxas.</i>"]
    return "\n".join(lines)


def week_key(now_ms):
    year, week, _ = datetime.fromtimestamp(now_ms / 1000, timezone.utc).isocalendar()
    return f"{year}-W{week:02d}"


# ======================================================================
# MENSAGENS
# ======================================================================
# Mensagens do Sniper no Telegram.
log = logging.getLogger("robo_sniper.alerts")




def price(x, ref=None):
    """Formata com casas decimais pela ordem de grandeza de ref (mesmo padrão em toda a mensagem).

    Preços abaixo de 0,01 levam 5 algarismos significativos: 0.0000050422, nunca notação científica.
    """
    v = abs(ref if ref else x)
    if v >= 0.01 or v == 0:
        digits = 2 if v >= 100 else 4 if v >= 1 else 6
    else:
        digits = min(12, 4 - int(f"{v:e}".split("e")[1]))
    return f"{x:,.{digits}f}"


def mexc_style(x, ref=None):
    """Como a MEXC mostra preços muito pequenos: 0.0000050422 -> 0.0{5}50422."""
    text = price(x, ref)
    if not text.startswith("0.0000"):
        return text
    decimals = text[2:]
    zeros = len(decimals) - len(decimals.lstrip("0"))
    return f"0.0{{{zeros}}}{decimals[zeros:]}"


def mexc_line(entry, stop, tps):
    """Linha extra para moedas de preço minúsculo, no mesmo formato do app da MEXC."""
    if abs(entry) >= 0.0001:
        return []
    parts = [f"entrada {mexc_style(entry, entry)}", f"stop {mexc_style(stop, entry)}"]
    parts += [f"TP{i} {mexc_style(tp, entry)}" for i, tp in enumerate(tps, 1)]
    return ["🔢 <b>Como aparece na MEXC:</b> " + " • ".join(parts)]


def usdt(x):
    return f"{x:,.2f}"


def amount(x):
    return f"{x:,.{0 if x >= 1000 else 2 if x >= 10 else 4 if x >= 0.1 else 6}f}"


def pct(target, entry):
    return (target - entry) / entry * 100


class Clock:
    def __init__(self, tz_name):
        self.tz = None
        if ZoneInfo and tz_name:
            try:
                self.tz = ZoneInfo(tz_name)
            except Exception:  # tzdata ausente no servidor
                self.tz = timezone(timedelta(hours=-3)) if tz_name == "America/Sao_Paulo" else None
        self.label = {"America/Sao_Paulo": "BRT"}.get(tz_name, tz_name)

    def fmt(self, ms):
        utc = datetime.fromtimestamp(ms / 1000, timezone.utc)
        text = utc.strftime("%d/%m %H:%M UTC")
        if self.tz:
            text += f" ({utc.astimezone(self.tz).strftime('%H:%M')} {self.label})"
        return text


def _email_value(value):
    return "" if not value or value.startswith("COLE_AQUI") else value.strip()


def email_copy(text):
    """Manda uma cópia da mensagem para o Gmail, em segundo plano (se falhar, só registra no log)."""
    to = _email_value(os.environ.get("EMAIL_TO", "") or EMAIL_TO)
    password = _email_value(os.environ.get("EMAIL_APP_PASSWORD", "") or EMAIL_APP_PASSWORD).replace(" ", "")
    if not (to and password and text):
        return
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    first = plain.splitlines()[0] if plain else ""
    msg = EmailMessage()
    msg["From"], msg["To"] = to, to
    msg["Subject"] = f"[Robôs] {EMAIL_ROBOT}: {first[:150]}"
    msg.set_content(plain)

    def run():
        for port in (465, 587):
            try:
                if port == 465:
                    server = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20)
                else:
                    server = smtplib.SMTP("smtp.gmail.com", 587, timeout=20)
                    server.starttls()
                with server:
                    server.login(to, password)
                    server.send_message(msg)
                return
            except Exception as exc:  # porta bloqueada pela hospedagem, senha errada etc.
                logging.getLogger("email").warning("E-mail não enviado pela porta %d: %s", port, exc)

    threading.Thread(target=run, daemon=True).start()


class Notifier:
    def __init__(self, cfg):
        self.cfg = cfg
        self.clock = Clock(cfg.display_tz)
        self.http = requests.Session()

    # ------------------------------------------------------------ transporte
    def send(self, text):
        email_copy(text)
        if not (self.cfg.telegram_token and self.cfg.telegram_chat_id):
            log.info("[TELEGRAM DESATIVADO]\n%s", text)
            return True
        url = f"https://api.telegram.org/bot{self.cfg.telegram_token}/sendMessage"
        body = {"chat_id": self.cfg.telegram_chat_id, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True}
        for attempt in range(4):
            try:
                response = self.http.post(url, json=body, timeout=15)
                if response.status_code == 429:
                    wait = response.json().get("parameters", {}).get("retry_after", 5)
                    time.sleep(float(wait) + 1)
                    continue
                if response.ok:
                    return True
                log.error("Telegram HTTP %s: %s", response.status_code, response.text[:300])
                return False
            except requests.RequestException as exc:
                log.warning("Telegram falhou (%s), tentativa %d", exc, attempt + 1)
                time.sleep(2 ** attempt)
        return False

    # ------------------------------------------------------------ mensagens
    PHASE_LABEL = {"IMPULSO": "em impulso", "PULLBACK": "em pullback", "ZONA": "na zona de ouro",
                   "PROFUNDO": "abaixo da zona (0,618–0,786)", "INVALIDADO": "invalidado"}

    def frame_line(self, tf, frame, direction):
        if not frame:
            return f"{tf}: sem setup"
        side, phase = frame
        mark = "✅" if side == direction and phase != "INVALIDADO" else "↔️" if phase == "PULLBACK" else "⚠️"
        phase_text = self.PHASE_LABEL[phase]
        if side == "SHORT" and phase == "PROFUNDO":
            phase_text = "acima da zona (0,618–0,786)"
        return f"{tf}: {'LONG' if side == 'LONG' else 'SHORT'} {phase_text} {mark}"

    def signal_message(self, market, signal, valid_until_ms):
        e = ref = signal.entry
        d = signal.details
        long = signal.direction == "LONG"
        side = "🟢 LONG" if long else "🔴 SHORT"
        lev = suggested_leverage(signal, self.cfg.max_leverage)
        risk = self.cfg.risk_usdt
        tp = signal.tps[0]
        fib = f"{d['fib']:.3f}".rstrip("0").replace(".", ",")
        top = "topo" if long else "fundo"
        st = " ".join(f"{'D' if tf == '1d' else tf} {'↑' if v > 0 else '↓' if v < 0 else '–'}" for tf, v in d["st"].items())
        gain = f" • +{usdt(risk * signal.rr(tp))} USDT" if risk else ""
        lines = [
            f"📡 <b>RADAR BTC</b> • 🎯 Sniper — {side}",
            f"<b>#{html.escape(market.pair)}</b> • {market.exchange} Futuros",
            f"Setup: rompeu a SMA 21 com volume {d['vol_break']:.1f}× a média e confirmou; pullback com volume ".replace(".", ",")
            + f"secando ({d['vol_ratio']:.2f}× o do impulso)".replace(".", ","),
            f"⏰ {self.clock.fmt(signal.candle_time_ms + 30 * 60_000)}",
            "",
            f"📌 <b>Ordem: {signal.order_type}</b> em <code>{price(e, ref)}</code> (Fibo {fib})",
            f"🛑 <b>Stop:</b> <code>{price(signal.stop, ref)}</code> ({pct(signal.stop, e):+.2f}%, {'abaixo do fundo' if long else 'acima do topo'} do rompimento"
            + (f" • −{usdt(risk)} USDT)" if risk else ")"),
            f"✅ <b>Alvo:</b> <code>{price(tp, ref)}</code> ({pct(tp, e):+.2f}% • {signal.rr(tp):.1f}R{gain}) — "
            f"{d['target_label']}",
            *mexc_line(e, signal.stop, signal.tps),
            f"⚙️ <b>Alavancagem máx.:</b> {lev}x (isolada; acima disso a liquidação chega antes do stop; "
            "se a corretora permitir menos para o par, use o máximo dela)",
            *self.position_lines(market, signal, lev),
            "",
            f"📍 Preço agora: <code>{price(signal.last_price, ref)}</code> (entrada a {pct(e, signal.last_price):+.2f}%)",
            f"📐 Fibo do 30m: {price(d['start'], ref)} → {top} {price(d['end'], ref)}",
            "🧭 " + " • ".join(self.frame_line(tf, d["frames"].get(tf), signal.direction)
                              for tf in ("2h", "4h", "1d")).replace("1d:", "D (contexto):"),
            f"📈 SuperTrend 1-2-10: {st}",
            f"🔎 Score {signal.score}/100 • 💧 Volume 24h: {market.quote_volume / 1e6:,.0f}M USDT",
            "",
            f"⌛ Cancelar se não executar até {self.clock.fmt(valid_until_ms)} ou se o preço passar do {top} "
            f"<code>{price(d['end'], ref)}</code> antes.",
            f"🔁 Saída única no alvo. Se depois de passar do {top} o 30m romper a SMA 21 contra, com volume, "
            "o robô avisa para sair.",
            "<i>Alerta informativo, não é recomendação de investimento.</i>",
        ]
        return "\n".join(lines)

    def position_lines(self, market, signal, lev):
        """Tamanho da posição e margem para arriscar RISK_USDT no stop."""
        if not self.cfg.risk_usdt:
            return []
        p = position_plan(signal, self.cfg.risk_usdt, lev)
        coin = html.escape(market.pair.removesuffix("USDT"))
        return [f"💰 <b>Posição:</b> {usdt(p['size_usdt'])} USDT ({amount(p['qty'])} {coin}) • "
                f"margem {usdt(p['margin'])} USDT a {lev}x",
                f"<i>Risco de {usdt(self.cfg.risk_usdt)} USDT no stop; valores sem taxas. "
                "Confira a alavancagem do par antes de enviar.</i>"]

    def event_message(self, trade, event, level, ts_ms):
        e = ref = trade["entry"]
        manage = ""
        if "stop" in trade and trade.get("tps"):
            manage = (f"\n<i>Se a sua ordem já executou na corretora, siga com o stop "
                      f"<code>{price(trade['stop'], ref)}</code> e o alvo <code>{price(trade['tps'][0], ref)}</code> do alerta.</i>")
        if event == "ENTRADA":
            text = f"📥 {trade['order_type']} executada em <code>{price(e, ref)}</code>"
        elif event == "EXPIRADO":
            text = f"⌛ {trade['order_type']} em <code>{price(e, ref)}</code> não executou no prazo. Cancele a ordem." + manage
        elif event == "RETOMOU":
            text = (f"↪️ O preço passou de <code>{price(level, ref)}</code> sem voltar à zona: setup perdido. "
                    f"Cancele a {trade['order_type']} em <code>{price(e, ref)}</code>.") + manage
        elif event == "SAIDA":
            text = (f"🔁 <b>Rompimento contrário no 30m: saia a mercado</b> (~<code>{price(level, ref)}</code>, "
                    f"{pct(level, e):+.2f}%)")
        else:
            label = {"TP": "✅ Alvo atingido", "STOP": "🛑 Stop atingido",
                     "BREAKEVEN": "⚖️ Saída no zero a zero", "TEMPO": "⏱ Encerrado por tempo (feche a posição)"}[event]
            text = f"{label} em <code>{price(level, ref)}</code> ({pct(level, e):+.2f}%)"
        return (f"<b>RADAR BTC</b> • Sniper • #{html.escape(trade['pair'])} {trade['direction']} ({trade['exchange']})\n"
                f"{text}\n⏰ {self.clock.fmt(ts_ms)}")

    def exit_lines(self, shadows):
        """Saída antecipada (rompimento contrário): salvou do stop ou tirou antes do alvo?"""
        if not shadows:
            return "🔁 <b>Saída antecipada</b>: nenhuma na semana."
        done = [sh for sh in shadows if sh["result"]]
        count = {k: sum(sh["result"] == k for sh in done) for k in ("SALVOU", "TIROU_CEDO", "SEM_DESFECHO")}
        lines = [f"🔁 <b>Saída antecipada</b>: {len(shadows)} • salvou do stop: {count['SALVOU']} • "
                 f"tirou antes do alvo: {count['TIROU_CEDO']} • sem desfecho: {count['SEM_DESFECHO']}"
                 + (f" • em observação: {len(shadows) - len(done)}" if len(done) < len(shadows) else "")]
        if done:
            out = sum(sh["exit_r"] for sh in done)
            held = sum(sh["held_r"] for sh in done)
            verdict = "a saída ajudou" if out > held else "segurar teria rendido mais" if held > out else "empate"
            lines.append(f"Saindo: {out:+.1f}R • segurando: {held:+.1f}R → {verdict}")
        return "\n".join(lines)

    def block_lines(self, blocks):
        size = self.cfg.block_size
        if not blocks:
            return f"🧮 <b>Fórmula {size}/{size}</b>: nenhuma operação encerrada ainda."
        lines = [f"🧮 <b>Fórmula {size}/{size}</b> (meta: 60% de acerto por bloco)"]
        for n, count, wins, r in blocks[-3:]:
            status = "atual" if count < size else "completo"
            lines.append(f"Bloco {n} ({status}): {count}/{size} • acerto {wins / count * 100:.0f}% • {r:+.1f}R")
        return "\n".join(lines)

    def summary_message(self, day, trades, blocks=()):
        stats = {"tp": 0, "stop": 0, "exit": 0, "expired": 0, "running": 0, "other": 0}
        for t in trades:
            if t["status"] != "ENCERRADO":
                stats["running"] += 1
            elif t["tp_hits"] > 0:
                stats["tp"] += 1
            elif t["result"] == "STOP":
                stats["stop"] += 1
            elif t["result"] == "SAIDA":
                stats["exit"] += 1
            elif t["result"] == "EXPIRADO":
                stats["expired"] += 1
            else:
                stats["other"] += 1
        names = {"TP1": "ALVO", "SAIDA": "SAÍDA (rompimento contrário)", "EXPIRADO": "NÃO EXECUTOU"}
        lines = [f"📡 <b>RADAR BTC</b> • 🎯 Sniper — resumo do dia {day}",
                 f"Sinais: {len(trades)} • Alvo: {stats['tp']} • Stop: {stats['stop']} • Saída antecipada: "
                 f"{stats['exit']} • Não executadas: {stats['expired']} • Em andamento: {stats['running']}", ""]
        for t in trades:
            tag = names.get(t["result"], t["result"] or t["status"])
            lines.append(f"• {html.escape(t['pair'])} {t['order_type']} ({t['exchange']}) — {tag}")
        lines += ["", self.block_lines(list(blocks))]
        return "\n".join(lines)

    # ------------------------------------------------------------ ST200
    ST_TITLE = "📡 <b>RADAR BTC</b> • 📈 ST200"

    def header(self, market, tf, signal):
        side = "🟢 LONG" if signal.direction == "LONG" else "🔴 SHORT"
        return f"{self.ST_TITLE} — {side} • <b>#{html.escape(market.pair)}</b> {tf} • {market.exchange}"

    def info_message(self, market, tf, signal):
        """Avisos de etapa sem plano: compressão, explosão (e encostou sem alvo que pague)."""
        d = signal.details
        ref = d.get("s200") or 1
        long = signal.direction == "LONG"
        lado = "abaixo" if long else "acima"
        trend = "venda" if long else "compra"
        fundo = "fundos subindo" if long else "topos descendo"
        if signal.stage == "COMPRESSAO":
            body = (f"📡 <b>Compressão</b> {lado} da SMA 200: {d['flips']} viradas da SuperTrend, {fundo}; a trend de "
                    f"{trend} está a {str(round(d['gap'], 1)).replace('.', ',')} ATR da 200 (<code>{price(d['s200'], ref)}</code>).\n"
                    "Ainda não é entrada: o aviso de entrada vem quando a trend encostar na 200.")
        elif signal.stage == "EXPLOSAO":
            body = (f"💥 <b>Explosão</b>: cruzou a SMA 200 (<code>{price(d['s200'], ref)}</code>) com volume "
                    f"{str(round(d['vol'], 1)).replace('.', ',')}× a média depois de {d['flips']} viradas da SuperTrend.\n"
                    "Não corra atrás: o aviso de entrada vem no pullback, quando a SMA 8 virar.")
        else:
            body = (f"📡 <b>A trend de {trend} encostou na SMA 200</b> (<code>{price(d['s200'], ref)}</code>), "
                    f"{fundo} ({d['flips']} viradas).\n"
                    "Fique de olho: o aviso de entrada vem no pullback, depois que o preço explodir a 200.")
        return f"{self.header(market, tf, signal)}\n{body}\n⏰ {self.clock.fmt(signal.candle_time_ms)}"

    def st_plan_message(self, market, tf, signal):
        e = ref = signal.entry
        d = signal.details
        long = signal.direction == "LONG"
        lev = suggested_leverage(signal, self.cfg.max_leverage)
        risk = self.cfg.risk_usdt
        tp = signal.tps[0]
        if signal.stage == "ENCOSTOU":
            etapa = (f"Etapa: a trend de {'venda' if long else 'compra'} encostou na SMA 200 — "
                     f"{'long' if long else 'short'} de antecipação ({d['flips']} viradas, "
                     f"{'fundos subindo' if long else 'topos descendo'})")
            stop_txt = f"{'abaixo do último fundo' if long else 'acima do último topo'}"
        else:
            etapa = ("Etapa: explodiu a SMA 200 e fez o pullback sem perdê-la; a SMA 8 virou "
                     f"({'compra' if long else 'venda'} na trend)")
            stop_txt = f"{'abaixo' if long else 'acima'} do pullback / da trend"
        gain = f" • +{usdt(risk * signal.rr(tp))} USDT" if risk else ""
        lines = [
            self.header(market, tf, signal),
            etapa,
            f"⏰ {self.clock.fmt(signal.candle_time_ms)}",
            "",
            f"📌 <b>Entrada: {'BUY' if long else 'SELL'} a mercado</b> ~<code>{price(e, ref)}</code>",
            f"🛑 <b>Stop:</b> <code>{price(signal.stop, ref)}</code> ({pct(signal.stop, e):+.2f}%, {stop_txt}"
            + (f" • −{usdt(risk)} USDT)" if risk else ")"),
            f"✅ <b>Alvo:</b> <code>{price(tp, ref)}</code> ({pct(tp, e):+.2f}% • {signal.rr(tp):.1f}R{gain}) — "
            f"{d['target_label']}",
            *mexc_line(e, signal.stop, signal.tps),
            f"⚙️ <b>Alavancagem máx.:</b> {lev}x (isolada; acima disso a liquidação chega antes do stop; "
            "se a corretora permitir menos para o par, use o máximo dela)",
            *self.position_lines(market, signal, lev),
            "",
            f"📏 SMA 200: <code>{price(d['s200'], ref)}</code>"
            + (f" • 🧭 SuperTrend do {d['htf'][0].replace('1d', 'diário')}: "
               f"{'compra' if d['htf'][1] > 0 else 'venda' if d['htf'][1] < 0 else 'sem leitura'}"
               f"{' ✅' if d['htf'][1] == (1 if long else -1) else ''}" if d.get("htf") else ""),
            f"🔁 Saída: se, depois de ficar {'acima' if long else 'abaixo'} da 200, o preço fechar de volta "
            f"{'abaixo' if long else 'acima'} dela com a trend {'em venda' if long else 'em compra'}, o robô avisa para sair.",
            "<i>Alerta informativo, não é recomendação de investimento.</i>",
        ]
        return "\n".join(lines)

    def st_event_message(self, trade, event, level, ts_ms):
        e = ref = trade["entry"]
        if event == "SAIDA":
            text = (f"🔁 <b>O setup virou (perdeu a SMA 200 com a trend contra): saia a mercado</b> "
                    f"(~<code>{price(level, ref)}</code>, {pct(level, e):+.2f}%)")
        else:
            label = {"TP": "✅ Alvo atingido", "STOP": "🛑 Stop atingido",
                     "TEMPO": "⏱ Encerrado por tempo (feche a posição)"}[event]
            text = f"{label} em <code>{price(level, ref)}</code> ({pct(level, e):+.2f}%)"
        return (f"<b>RADAR BTC</b> • ST200 • #{html.escape(trade['pair'])} {trade['tf']} {trade['direction']} "
                f"({trade['exchange']})\n{text}\n⏰ {self.clock.fmt(ts_ms)}")


    # ------------------------------------------------------------ resumo do Radar BTC
    def radar_summary(self, day, trades, blocks=()):
        names = {"TP1": "ALVO", "SAIDA": "SAÍDA", "EXPIRADO": "NÃO EXECUTOU"}
        lines = [f"📡 <b>RADAR BTC</b> — resumo do dia {day}"]
        for robot, label in (("SNIPER", "🎯 Sniper"), ("ST200", "📈 ST200")):
            group = [t for t in trades if t.get("robot") == robot]
            if not group:
                continue
            done = [t for t in group if t["status"] == "ENCERRADO"]
            lines += ["", f"<b>{label}</b>: {len(group)} • alvo {sum(t['result'] == 'TP1' for t in done)} • "
                          f"stop {sum(t['result'] == 'STOP' for t in done)} • saída {sum(t['result'] == 'SAIDA' for t in done)}"
                          f" • em andamento {len(group) - len(done)}"]
            for t in group:
                tag = names.get(t["result"], t["result"] or t["status"])
                lines.append(f"• {html.escape(t['pair'])} {t['order_type']} — {tag}")
        lines += ["", self.block_lines(list(blocks))]
        return "\n".join(lines)


# ======================================================================
# PROGRAMA PRINCIPAL
# ======================================================================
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
