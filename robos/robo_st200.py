"""SuperTrend 200 — a dica do Daniel: a SuperTrend comprimindo contra a SMA 200, só cripto.

A cada vela fechada (15m, 30m, 1h, 2h, 4h e 6h), varre os futuros USDT-M da OKX e da MEXC (volume mínimo, só cripto)
e avisa no Telegram as entradas do setup: a trend encostando na 200 (antecipação) e o pullback depois
da explosão. Para as moedas da lista WATCH também avisa as etapas (compressão e explosão). Os alertas de entrada trazem
stop, alvo, alavancagem e margem; o robô acompanha cada operação e avisa alvo, stop e a saída quando
o setup vira (o preço perde a 200 com a trend contra).

Uso:
  python robo_st200.py                 # loop contínuo (modo servidor)
  python robo_st200.py --scan-now      # uma varredura agora (teste; não registra)
  python robo_st200.py --test-telegram # envia mensagem de teste
  python robo_st200.py --report        # envia o relatório semanal agora

Arquivo único: o token e o chat_id do Telegram ficam logo abaixo, na seção CONFIG.
"""
import html
import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace

import requests

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

# ======================================================================
# CONFIG
# ======================================================================
# Configuração do SuperTrend 200.
#
# Os valores vêm das constantes abaixo, de variáveis de ambiente ou de um arquivo `.env.st200`
# na mesma pasta (que têm prioridade).
BASE_DIR = Path(__file__).resolve().parent

# >>> PREENCHA AQUI os dados do bot do Telegram (o mesmo bot do antigo Profile) <<<
TELEGRAM_TOKEN = "COLE_AQUI_O_TOKEN_DO_BOTFATHER"
TELEGRAM_CHAT_ID = "COLE_AQUI_O_CHAT_ID"

# Varre todas as moedas da OKX e da MEXC com pelo menos este volume em 24h (como o Sniper), fora as que
# subiram ou caíram mais que MAX_CHANGE_24H (manipulação). Os alertas de ENTRADA valem para todas.
MIN_VOLUME_USDT = 10_000_000
MAX_CHANGE_24H = 30.0

# Moedas que também recebem os avisos de etapa (compressão e explosão). Para todas, use INFO_ALL = True.
WATCH = ["BTC", "ETH", "SOL", "XRP", "BNB"]
INFO_ALL = False

# Antecipação (a trend encostou na 200): False = só aviso, sem plano; a entrada é no pullback depois da explosão.
ANTICIPATION_ENTRIES = False

# Filtro do tempo maior: só entra se a SuperTrend do tempo maior estiver a favor
# (15m, 30m e 1h olham o 4h; 2h, 4h e 6h olham o diário).
HTF_FILTER = True
HTF_FOR = {"15m": "4h", "30m": "4h", "1h": "4h", "2h": "1d", "4h": "1d", "6h": "1d"}

# Limites de alertas de entrada.
MAX_ALERTS_PER_SCAN = 3
MAX_ALERTS_PER_DAY = 20
MAX_SAME_DIRECTION = 4

# Tempos gráficos analisados (o setup é o mesmo em todos): 15m, 30m, 1h, 2h, 4h e 6h.
TIMEFRAMES = ["15m", "30m", "1h", "2h", "4h", "6h"]
ALLOWED_TIMEFRAMES = ("15m", "30m", "1h", "2h", "4h", "6h")

# Horas que cada operação é acompanhada antes de encerrar por tempo.
TRACK_HOURS = {"15m": 48, "30m": 72, "1h": 120, "2h": 168, "4h": 240, "6h": 336}

# Quanto você aceita perder (em USDT) se o stop for atingido.
RISK_USDT = 5.0

# Teto da alavancagem sugerida. A sugestão já respeita a regra "liquidação a pelo menos o dobro da distância do
# stop"; confira também o máximo que a corretora permite para o par.
MAX_LEVERAGE = 125

# O alvo precisa pagar pelo menos este múltiplo do risco.
MIN_RR = 1.5

# True = ao ligar, faz uma varredura de TESTE (não registra). Depois volte para False.
SCAN_NOW_ON_START = False


def load_env_file(path):
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _str(name, default=""):
    return os.environ.get(name, default).strip()


def _filled(value):
    return "" if value.startswith("COLE_AQUI") else value.strip()


def _int(name, default):
    try:
        return int(_str(name) or default)
    except ValueError:
        return default


def _float(name, default):
    try:
        return float(_str(name) or default)
    except ValueError:
        return default


def _bool(name, default):
    value = _str(name).lower()
    if not value:
        return default
    return value in ("1", "true", "sim", "yes", "on")


def _list(name, default):
    value = _str(name)
    return [x.strip() for x in value.split(",") if x.strip()] if value else list(default)


@dataclass
class Config:
    telegram_token: str = ""
    telegram_chat_id: str = ""
    display_tz: str = "America/Sao_Paulo"
    watch: list = field(default_factory=lambda: list(WATCH))
    info_all: bool = False
    anticipation_entries: bool = False
    htf_filter: bool = True
    htf_for: dict = field(default_factory=lambda: dict(HTF_FOR))
    okx_top: int = 300
    mexc_top: int = 200
    min_volume_usdt: float = 10_000_000
    max_change_24h: float = 30.0
    universe_refresh_min: int = 60
    max_alerts_per_scan: int = 3
    max_alerts_per_day: int = 20
    max_same_direction: int = 4
    timeframes: list = field(default_factory=lambda: list(TIMEFRAMES))
    exchange_priority: list = field(default_factory=lambda: ["OKX", "MEXC"])
    extra_block: set = field(default_factory=set)
    mexc_ranking: str = "volume"

    # Setup
    window: int = 60            # velas olhadas para a compressão
    min_flips: int = 3          # viradas da SuperTrend na compressão
    slope_n: int = 10           # a 200 "cai" se está abaixo de 10 velas atrás
    compress_gap: float = 3.0   # aviso de compressão: cabeça da trend a até 3 ATR da 200
    touch_gap: float = 0.5      # encostou: cabeça da trend a até 0,5 ATR da 200 (ou além)
    vol_mult: float = 1.0       # explosão: volume >= média de 20
    pull_window: int = 24       # velas depois da explosão em que vale o pullback
    pull_touch: float = 0.5     # pullback chega a até 0,5 ATR da 200
    pierce: float = 0.25        # pode furar a 200 em até 0,25 ATR sem invalidar
    stop_buffer_atr: float = 0.2
    stop_min_atr: float = 1.0   # stop a pelo menos 1 ATR da entrada (fora do ruído)
    min_stop_pct: float = 0.3
    max_stop_pct: float = 8.0
    min_rr: float = 1.5

    # Controle
    risk_usdt: float = 5.0
    max_leverage: int = 125
    track_hours: dict = field(default_factory=lambda: dict(TRACK_HOURS))
    report_weekday: int = 6
    report_hour_utc: int = 12
    scan_now_on_start: bool = False
    close_delay_sec: int = 20
    state_file: Path = BASE_DIR / "state_st200.json"


def load_config():
    load_env_file(BASE_DIR / ".env.st200")
    return Config(
        telegram_token=_str("TELEGRAM_TOKEN") or _filled(TELEGRAM_TOKEN),
        telegram_chat_id=_str("TELEGRAM_CHAT_ID") or _filled(TELEGRAM_CHAT_ID),
        display_tz=_str("DISPLAY_TZ", "America/Sao_Paulo"),
        watch=[x.upper() for x in _list("WATCH", WATCH)],
        info_all=_bool("INFO_ALL", INFO_ALL),
        anticipation_entries=_bool("ANTICIPATION_ENTRIES", ANTICIPATION_ENTRIES),
        htf_filter=_bool("HTF_FILTER", HTF_FILTER),
        okx_top=_int("OKX_TOP", 300),
        mexc_top=_int("MEXC_TOP", 200),
        min_volume_usdt=_float("MIN_VOLUME_USDT", MIN_VOLUME_USDT),
        max_change_24h=_float("MAX_CHANGE_24H", MAX_CHANGE_24H),
        universe_refresh_min=_int("UNIVERSE_REFRESH_MIN", 60),
        max_alerts_per_scan=_int("MAX_ALERTS_PER_SCAN", MAX_ALERTS_PER_SCAN),
        max_alerts_per_day=_int("MAX_ALERTS_PER_DAY", MAX_ALERTS_PER_DAY),
        max_same_direction=max(1, _int("MAX_SAME_DIRECTION", MAX_SAME_DIRECTION)),
        timeframes=[x for x in _list("TIMEFRAMES", TIMEFRAMES) if x in ALLOWED_TIMEFRAMES] or ["30m"],
        window=_int("WINDOW", 60),
        min_flips=_int("MIN_FLIPS", 3),
        slope_n=_int("SLOPE_N", 10),
        compress_gap=_float("COMPRESS_GAP", 3.0),
        touch_gap=_float("TOUCH_GAP", 0.5),
        vol_mult=_float("VOL_MULT", 1.0),
        pull_window=_int("PULL_WINDOW", 24),
        pull_touch=_float("PULL_TOUCH", 0.5),
        pierce=_float("PIERCE", 0.25),
        stop_buffer_atr=_float("STOP_BUFFER_ATR", 0.2),
        stop_min_atr=_float("STOP_MIN_ATR", 1.0),
        min_stop_pct=_float("MIN_STOP_PCT", 0.3),
        max_stop_pct=_float("MAX_STOP_PCT", 8.0),
        min_rr=_float("MIN_RR", MIN_RR),
        risk_usdt=max(0.0, _float("RISK_USDT", RISK_USDT)),
        max_leverage=max(1, _int("MAX_LEVERAGE", MAX_LEVERAGE)),
        report_weekday=_int("REPORT_WEEKDAY", 6) % 7,
        report_hour_utc=_int("REPORT_HOUR_UTC", 12) % 24,
        scan_now_on_start=_bool("SCAN_NOW_ON_START", SCAN_NOW_ON_START),
        close_delay_sec=_int("CLOSE_DELAY_SEC", 20),
        state_file=Path(_str("STATE_FILE") or BASE_DIR / "state_st200.json"),
    )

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
# STRATEGY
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
T, O, H, L, C, V = range(6)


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


def mirror(candles):
    """Gráfico espelhado: a venda vira compra (máxima e mínima trocam de lugar)."""
    return [(c[T], -c[O], -c[L], -c[H], -c[C], c[V]) for c in candles]


# ------------------------------------------------------------------ sinal

@dataclass
class Signal:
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


def _long(cs, cfg):
    """Análise no espaço de compra. Devolve Signal (preços no espaço de compra) ou None."""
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
                return Signal("LONG", "EXPLOSAO", cs[cross][T], candle_time_ms=cs[k][T],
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
                sig = Signal("LONG", "PULLBACK", cs[cross][T], entry, stop, [tp], cs[k][T],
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
            return Signal("LONG", "ENCOSTOU", episode, candle_time_ms=cs[k][T], details=details)
        entry = cl[k]
        stop = min(floor - cfg.stop_buffer_atr * a, entry - cfg.stop_min_atr * a)
        tp = s200[k] + (s200[k] - floor)
        sig = Signal("LONG", "ENCOSTOU", episode, entry, stop, [tp], cs[k][T],
                     dict(details, target_label="altura da compressão projetada acima da 200"))
        return sig if _plan_ok(sig, cfg) else Signal("LONG", "ENCOSTOU", episode, candle_time_ms=cs[k][T],
                                                     details=details)
    if gap <= cfg.compress_gap:
        return Signal("LONG", "COMPRESSAO", episode, candle_time_ms=cs[k][T], details=details)
    return None


def _plan_ok(sig, cfg):
    risk = sig.entry - sig.stop
    if risk <= 0 or not (cfg.min_stop_pct <= risk / abs(sig.entry) * 100 <= cfg.max_stop_pct):
        return False
    return sig.tps[0] > sig.entry and sig.rr(sig.tps[0]) >= cfg.min_rr


def _to_short(sig):
    sig.direction = "SHORT"
    sig.entry, sig.stop = -sig.entry, -sig.stop
    sig.tps = [-t for t in sig.tps]
    for key in ("s200", "head", "floor", "top", "pull_low"):
        if key in sig.details:
            sig.details[key] = -sig.details[key]
    if "target_label" in sig.details:
        sig.details["target_label"] = sig.details["target_label"].replace("acima da 200", "abaixo da 200")
    return sig


def analyze(candles, cfg):
    """Sinais (compra e venda) da última vela fechada."""
    out = []
    s = _long(candles, cfg)
    if s:
        out.append(s)
    s = _long(mirror(candles), cfg)
    if s:
        out.append(_to_short(s))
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

def suggested_leverage(signal, cap):
    """Alavancagem em que a liquidação (isolada) fica a pelo menos o dobro da distância do stop."""
    stop_pct = signal.risk / signal.entry * 100
    return int(max(1, min(cap, 100 // (2 * stop_pct + 1))))


def position_plan(signal, risk_usdt, leverage):
    size = risk_usdt * signal.entry / signal.risk
    return {"size_usdt": size, "qty": size / signal.entry, "margin": size / leverage}

# ======================================================================
# TRACKER
# ======================================================================
# Persistência do estado e acompanhamento das operações (entrada a mercado no alerta).
log = logging.getLogger("robo_st200.tracker")
T, O, H, L, C, V = range(6)
KEEP_CLOSED_MS = 15 * 86_400_000  # o relatório semanal precisa dos últimos 7 dias
FIVE_MIN_MS = 5 * 60_000


class State:
    def __init__(self, path):
        self.path = path
        self.data = {"trades": {}, "alerted": [], "summaries": [], "reports": []}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                log.error("estado ilegível (%s); começando do zero", exc)

    @property
    def trades(self):
        return self.data["trades"]

    def open_trades(self):
        return [t for t in self.trades.values() if t["status"] != "ENCERRADO"]

    def session_trades(self, key):
        return sorted((t for t in self.trades.values() if t["session"] == key), key=lambda t: t["created_ms"])

    def add(self, trade):
        self.trades[trade["id"]] = trade

    def save(self):
        now = time.time() * 1000
        self.data["trades"] = {k: t for k, t in self.trades.items()
                               if t["status"] != "ENCERRADO" or now - t["created_ms"] < KEEP_CLOSED_MS}
        self.data["alerted"] = self.data["alerted"][-500:]
        self.data["summaries"] = self.data["summaries"][-30:]
        self.data["reports"] = self.data["reports"][-30:]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def new_trade(market, tf, signal, session_key, created_ms, risk_usdt, track_hours):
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


def _close(trade, result, exit_price):
    trade["status"] = "ENCERRADO"
    trade["result"] = result
    trade["exit_price"] = exit_price


def advance(trade, candles):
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
# REPORT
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
    ]
    if any(t.get("score") for t, _ in closed):
        lines.append("<b>Por score</b>")
        for _, label in SCORE_BUCKETS:
            bucket = [r for t, r in closed if score_bucket(t["score"]) == label]
            if bucket:
                lines.append(_line(label, bucket))
    setups = sorted({t.get("order_type", t["direction"]) for t, _ in closed})
    lines += ["", "<b>Por tipo de entrada</b>"]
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
# ALERTS
# ======================================================================
# Mensagens do SuperTrend 200 no Telegram.
log = logging.getLogger("robo_st200.alerts")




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


class Notifier:
    def __init__(self, cfg):
        self.cfg = cfg
        self.clock = Clock(cfg.display_tz)
        self.http = requests.Session()

    # ------------------------------------------------------------ transporte
    def send(self, text):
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
    TITLE = "📈 <b>SUPERTREND 200</b>"

    def header(self, market, tf, signal):
        side = "🟢 LONG" if signal.direction == "LONG" else "🔴 SHORT"
        return f"{self.TITLE} — {side} • <b>#{html.escape(market.pair)}</b> {tf} • {market.exchange}"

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

    def plan_message(self, market, tf, signal):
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

    def position_lines(self, market, signal, lev):
        if not self.cfg.risk_usdt:
            return []
        p = position_plan(signal, self.cfg.risk_usdt, lev)
        coin = html.escape(market.pair.removesuffix("USDT"))
        return [f"💰 <b>Posição:</b> {usdt(p['size_usdt'])} USDT ({amount(p['qty'])} {coin}) • "
                f"margem {usdt(p['margin'])} USDT a {lev}x",
                f"<i>Risco de {usdt(self.cfg.risk_usdt)} USDT no stop; valores sem taxas. "
                "Confira a alavancagem e o TP/SL anexado antes de enviar.</i>"]

    def event_message(self, trade, event, level, ts_ms):
        e = ref = trade["entry"]
        if event == "SAIDA":
            text = (f"🔁 <b>O setup virou (perdeu a SMA 200 com a trend contra): saia a mercado</b> "
                    f"(~<code>{price(level, ref)}</code>, {pct(level, e):+.2f}%)")
        else:
            label = {"TP": "✅ Alvo atingido", "STOP": "🛑 Stop atingido",
                     "TEMPO": "⏱ Encerrado por tempo (feche a posição)"}[event]
            text = f"{label} em <code>{price(level, ref)}</code> ({pct(level, e):+.2f}%)"
        return (f"<b>SUPERTREND 200</b> • #{html.escape(trade['pair'])} {trade['tf']} {trade['direction']} "
                f"({trade['exchange']})\n{text}\n⏰ {self.clock.fmt(ts_ms)}")

    def summary_message(self, day, trades):
        names = {"TP1": "ALVO", "SAIDA": "SAÍDA (setup virou)"}
        stats = {k: 0 for k in ("TP1", "STOP", "SAIDA", "TEMPO")}
        running = 0
        for t in trades:
            if t["status"] != "ENCERRADO":
                running += 1
            elif t["result"] in stats:
                stats[t["result"]] += 1
        lines = [f"📈 <b>SUPERTREND 200</b> — resumo do dia {day}",
                 f"Operações: {len(trades)} • Alvo: {stats['TP1']} • Stop: {stats['STOP']} • Saída: {stats['SAIDA']} • "
                 f"Tempo: {stats['TEMPO']} • Em andamento: {running}", ""]
        for t in trades:
            tag = names.get(t["result"], t["result"] or t["status"])
            lines.append(f"• {html.escape(t['pair'])} {t['tf']} {t['order_type']} — {tag}")
        return "\n".join(lines)

# ======================================================================
# MAIN
# ======================================================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout, force=True)
log = logging.getLogger("robo_st200")

DAY_MS = 86_400_000
CANDLES = 300


def now_ms():
    return int(time.time() * 1000)


def day_key(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def markets_for(base):
    """Contratos da moeda nas corretoras, na ordem de prioridade (OKX, depois MEXC)."""
    return [Market("OKX", f"{base}-USDT-SWAP", base, f"{base}USDT", 0.0, 0.0, 0.0),
            Market("MEXC", f"{base}_USDT", base, f"{base}USDT", 0.0, 0.0, 0.0)]


class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.exchanges = build_exchanges(cfg)
        self.notifier = Notifier(cfg)
        self.state = State(cfg.state_file)
        self.universe = []
        self.universe_at = 0
        self.htf_cache = {}  # (corretora, símbolo, tempo) -> (vela de referência, tendência)

    # ------------------------------------------------------------ universo
    def refresh_universe(self, force=False):
        """Todas as moedas com volume mínimo (OKX primeiro), sem repetidas; as da WATCH sempre entram."""
        if not force and self.universe and now_ms() - self.universe_at < self.cfg.universe_refresh_min * 60_000:
            return
        limits = {"OKX": self.cfg.okx_top, "MEXC": self.cfg.mexc_top}
        per_exchange = {}
        for name, exchange in self.exchanges.items():
            if limits.get(name, 0) <= 0:
                continue
            try:
                markets = exchange.top_markets(limits[name], self.cfg.min_volume_usdt)
                per_exchange[name] = [m for m in markets if abs(m.change_pct) <= self.cfg.max_change_24h]
                log.info("%s: %d mercados", name, len(per_exchange[name]))
            except ExchangeError as exc:
                log.error("%s: falha ao montar universo: %s", name, exc)
        seen, universe = set(), []
        for name in self.cfg.exchange_priority + [n for n in per_exchange if n not in self.cfg.exchange_priority]:
            for market in per_exchange.get(name, []):
                if market.base in seen or any(same_asset(market, u) for u in universe):
                    continue
                seen.add(market.base)
                universe.append(market)
        universe.sort(key=lambda m: m.quote_volume, reverse=True)
        for base in self.cfg.watch:
            if base not in seen:
                universe.append(markets_for(base)[0])
        if universe:
            self.universe, self.universe_at = universe, now_ms()
        log.info("Universo total: %d moedas únicas", len(self.universe))

    def _map_markets(self, markets, func):
        """Executa func(market) em paralelo, respeitando o limite de cada corretora."""
        results, errors = [], 0
        groups = {}
        for m in markets:
            groups.setdefault(m.exchange, []).append(m)
        ordered = [m for batch in zip_longest(*groups.values()) for m in batch if m is not None]
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = {pool.submit(func, m): m for m in ordered}
            for future in as_completed(futures):
                try:
                    value = future.result()
                    if value is not None:
                        results.append((futures[future], value))
                except Exception as exc:  # uma moeda com erro não derruba a varredura
                    errors += 1
                    log.debug("%s %s: %s", futures[future].exchange, futures[future].symbol, exc)
        return results, errors

    # ------------------------------------------------------------ varredura
    def htf_trend(self, market, tf, now):
        """SuperTrend do tempo maior (+1 compra, -1 venda) ou 0 se não der para ler."""
        htf = self.cfg.htf_for.get(tf)
        if not htf:
            return 0
        size = INTERVALS[htf]
        key = (market.exchange, market.symbol, htf)
        cached = self.htf_cache.get(key)
        if cached and cached[0] == now - now % size:
            return cached[1]
        try:
            rows = closed_only(self.exchanges[market.exchange].candles(market.symbol, 120, htf), now, size)
            trend = supertrend(rows)[0][-1] if len(rows) >= 30 else 0
        except Exception as exc:
            log.warning("%s %s %s: %s", market.exchange, market.symbol, htf, exc)
            trend = 0
        self.htf_cache[key] = (now - now % size, trend)
        return trend

    def cooling(self, base, tf, signal, now, size):
        """Compressão e antecipação: um aviso por moeda/tempo/sentido a cada WINDOW velas."""
        if signal.stage not in ("COMPRESSAO", "ENCOSTOU"):
            return False
        last = self.state.data.setdefault("last_alert", {}).get(f"{base}:{tf}:{signal.direction}:{signal.stage}", 0)
        return now - last < self.cfg.window * size

    def mark(self, base, tf, signal, now):
        self.state.data.setdefault("last_alert", {})[f"{base}:{tf}:{signal.direction}:{signal.stage}"] = now

    def scan(self, tf, register=True):
        self.refresh_universe(force=not register)
        now = now_ms()
        size = INTERVALS[tf]
        key = day_key(now)
        track_hours = self.cfg.track_hours.get(tf, 72)
        markets = self.universe
        open_here = {(t["base"], t["direction"]) for t in self.state.open_trades() if t["tf"] == tf}
        need = {m.base for m in markets} | {b for b, _ in open_here}
        extra = [markets_for(b)[0] for b in need - {m.base for m in markets}]

        def fetch(market):
            rows = closed_only(self.exchanges[market.exchange].candles(market.symbol, CANDLES, tf), now, size)
            return rows if rows and now - (rows[-1][0] + size) < size else None

        started = time.time()
        results, errors = self._map_markets(markets + extra, fetch)
        log.info("Varredura %s: %d moedas em %.0fs, %d erros", tf, len(markets), time.time() - started, errors)
        alerted = set(self.state.data["alerted"])
        entries = []
        for market, rows in results:
            # Saída antecipada das operações abertas nesta moeda e neste tempo gráfico.
            for t in self.state.open_trades():
                if t["base"] == market.base and t["tf"] == tf:
                    for event, level, ts in exit_on_flip(t, rows, lost_200(rows, t["direction"], self.cfg),
                                                         above_200(rows, t["direction"])):
                        self.notifier.send(self.notifier.event_message(t, event, level, ts + size))
            for signal in analyze(rows, self.cfg):
                tag = f"{market.base}:{tf}:{signal.direction}:{signal.stage}:{signal.episode}"
                if register and tag in alerted:
                    continue
                if register and self.cooling(market.base, tf, signal, now, size):
                    continue  # a mesma compressão já foi avisada há pouco
                if signal.has_plan:
                    entries.append((market, rows, signal, tag))
                elif self.cfg.info_all or market.base in self.cfg.watch:
                    log.info("ETAPA %s %s %s %s", market.base, tf, signal.direction, signal.stage)
                    if self.notifier.send(self.notifier.info_message(market, tf, signal)) and register:
                        self.state.data["alerted"].append(tag)
                        self.mark(market.base, tf, signal, now)

        # Entradas: as que pagam mais primeiro, respeitando os limites.
        entries.sort(key=lambda e: e[2].rr(e[2].tps[0]), reverse=True)
        sent_today = len(self.state.session_trades(key))
        per_side = {}
        for t in self.state.open_trades():
            per_side[t["direction"]] = per_side.get(t["direction"], 0) + 1
        sent = 0
        for market, rows, signal, tag in entries:
            if self.cfg.htf_filter:
                want = 1 if signal.direction == "LONG" else -1
                trend = self.htf_trend(market, tf, now)
                if trend == -want:
                    log.info("%s %s %s %s ignorado: SuperTrend do %s contra", market.base, tf, signal.direction,
                             signal.stage, self.cfg.htf_for.get(tf))
                    continue
                signal.details["htf"] = (self.cfg.htf_for.get(tf), trend)
            if sent >= self.cfg.max_alerts_per_scan or (register and sent_today + sent >= self.cfg.max_alerts_per_day):
                break
            if register and any(t["base"] == market.base for t in self.state.open_trades()):
                continue
            if register and per_side.get(signal.direction, 0) >= self.cfg.max_same_direction:
                continue
            log.info("ENTRADA %s %s %s %s %.8g", market.base, tf, signal.direction, signal.stage, signal.entry)
            if self.notifier.send(self.notifier.plan_message(market, tf, signal)):
                sent += 1
                per_side[signal.direction] = per_side.get(signal.direction, 0) + 1
                if register:
                    self.state.add(new_trade(market, tf, signal, key, rows[-1][0] + size,
                                             self.cfg.risk_usdt, track_hours))
                    self.state.data["alerted"].append(tag)
                    self.mark(market.base, tf, signal, now)
        self.state.save()

    # ------------------------------------------------------------ acompanhamento
    def track(self):
        trades = self.state.open_trades()
        if not trades:
            return
        now = now_ms()
        for t in trades:
            ex = self.exchanges.get(t["exchange"])
            try:
                rows = closed_only(ex.candles(t["symbol"], 100, "5m"), now, FIVE_MIN_MS)
            except Exception as exc:
                log.warning("%s %s: sem velas de 5m (%s)", t["exchange"], t["symbol"], exc)
                continue
            for event, level, ts in advance(t, rows):
                self.notifier.send(self.notifier.event_message(t, event, level, ts))
        self.state.save()

    # ------------------------------------------------------------ ciclo
    def cycle(self):
        now = now_ms()
        try:
            self.track()
        except Exception:
            log.exception("Erro no acompanhamento")
        for tf in self.cfg.timeframes:
            if now % INTERVALS[tf] < FIVE_MIN_MS:  # a vela deste tempo gráfico acabou de fechar
                try:
                    self.scan(tf)
                except Exception:
                    log.exception("Erro na varredura %s", tf)
        if now % DAY_MS >= 15 * 60_000:
            key = day_key(now - DAY_MS)
            if key not in self.state.data["summaries"]:
                trades = self.state.session_trades(key)
                if trades:
                    self.notifier.send(self.notifier.summary_message(key, trades))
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
        self.notifier.send(weekly_report(list(self.state.trades.values()), now, "SUPERTREND 200", self.cfg.risk_usdt))
        if not force:
            self.state.data["reports"].append(key)
            self.state.save()

    def run_forever(self):
        c = self.cfg
        self.notifier.send(
            "📈 <b>SUPERTREND 200 online</b> — SuperTrend 1-2-10 comprimindo contra a SMA 200\n"
            f"Varre OKX + MEXC (volume ≥ {c.min_volume_usdt / 1e6:,.0f}M USDT) • stop mín. {c.stop_min_atr:g} ATR • "
            f"tempos: {', '.join(c.timeframes)} • risco {c.risk_usdt:g} USDT • "
            f"alvo mín. {c.min_rr:g}R\n"
            f"Entradas: {'antecipação e ' if c.anticipation_entries else ''}pullback depois da explosão"
            f"{' • filtro do tempo maior (4h/D)' if c.htf_filter else ''} • avisos de etapa: {', '.join(c.watch)}"
        )
        if c.scan_now_on_start:
            self.notifier.send("🧪 Varredura de TESTE (sinais não registrados):")
            for tf in c.timeframes:
                self.scan(tf, register=False)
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
        ok = bot.notifier.send("✅ SuperTrend 200: teste de conexão com o Telegram.")
        print("Mensagem enviada" if ok else "Falha no envio")
        return
    if "--report" in argv:
        bot.weekly_report(force=True)
        return
    if "--scan-now" in argv:
        for tf in cfg.timeframes:
            bot.scan(tf, register=False)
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
