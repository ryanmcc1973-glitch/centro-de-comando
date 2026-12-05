"""Robô Ásia — plano de ordens programadas para a sessão asiática.

Todo dia, antes da Ásia (padrão 22:00 UTC), varre o top da MEXC (melhores do
dia) e as maiores da OKX (futuros USDT-M), monta as ordens pendentes
de strategy.py e envia ao Telegram: tipo de ordem, entrada, stop e TPs.
Depois acompanha cada ordem até a execução, os alvos, o stop ou o cancelamento
no fim da sessão.

Uso:
  python robo_asia.py                 # loop contínuo (modo servidor)
  python robo_asia.py --plan-now      # monta e envia o plano agora (teste; não registra)
  python robo_asia.py --test-telegram # envia mensagem de teste
  python robo_asia.py --report        # envia o relatório semanal agora

Arquivo único: o token e o chat_id do Telegram ficam logo abaixo, na seção CONFIG.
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
# Configuração do Robô Ásia.
#
# Os valores vêm de variáveis de ambiente ou de um arquivo `.env` na mesma pasta
# (útil em painéis como a Wispbyte/Pterodactyl, onde não dá para definir
# variáveis livremente). Variáveis de ambiente reais têm prioridade sobre o .env.
BASE_DIR = Path(__file__).resolve().parent

# >>> MAIS FÁCIL: deixe este arquivo como está e ponha os dados em "credenciais_asia.txt", na mesma pasta
#     ou numa pasta "credenciais" ao lado dele
#     (TELEGRAM_TOKEN=..., TELEGRAM_CHAT_ID=..., EMAIL_TO=..., EMAIL_APP_PASSWORD=..., um por linha).
#     Ele vale por cima dos campos abaixo; para atualizar o robô, é só trocar este arquivo. <<<
# >>> PREENCHA AQUI os dados do seu bot do Telegram <<<
# (se existir um arquivo .env com esses nomes, ele tem prioridade)
TELEGRAM_TOKEN = "COLE_AQUI_O_TOKEN_DO_BOTFATHER"
TELEGRAM_CHAT_ID = "COLE_AQUI_O_CHAT_ID"

# >>> CÓPIA DOS ALERTAS NO GMAIL (para o Claude Duet acompanhar) <<<
# Cada mensagem do Telegram também vai por e-mail, com o assunto começando por "[Robôs]".
# Deixe "COLE_AQUI..." para não mandar e-mail. A senha é a "senha de app" do Google (16 letras),
# não a senha normal do Gmail.
EMAIL_TO = "COLE_AQUI_O_SEU_GMAIL"
EMAIL_APP_PASSWORD = "COLE_AQUI_A_SENHA_DE_APP"
EMAIL_ROBOT = "Ásia"

# True = ao ligar, envia um plano de TESTE na hora (não registra as ordens).
# Útil para conferir no Telegram se está tudo funcionando; depois volte para False.
PLAN_NOW_ON_START = False

# Ações, commodities e pré-IPO já ficam de fora. Para bloquear mais algum símbolo,
# coloque aqui, por exemplo: EXTRA_BLOCKLIST = ["XYZ", "ABC"]
EXTRA_BLOCKLIST = []

# Teto da alavancagem sugerida em cada ordem (a sugestão já é menor quando o stop é largo).
MAX_LEVERAGE = 20

# Quanto você aceita perder (em USDT) se o stop for atingido. O robô calcula o
# tamanho da posição, a margem e o lucro em cada TP a partir deste valor.
# Quantos alvos cada sinal usa (1 a 3). Com 2: metade da posição no TP1 e metade no TP2.
TP_COUNT = 2

RISK_USDT = 5.0


# Aviso de volume de clímax contra (05/12): tempo gráfico conferido com a operação no lucro. Só avisa.
CLIMAX_TF = "1h"

# Moeda que já estava no plano da sessão anterior perde estes pontos na nota (evita repetir sempre as mesmas).
REPEAT_PENALTY = 10

# Máximo de ordens no mesmo lado (todas LONG ou todas SHORT) por plano. As altcoins andam juntas: muitas no mesmo lado viram uma aposta só.
MAX_SAME_DIRECTION = 6

# Filtro do BTC: com o BTC subindo no 1h (acima da EMA21, que sobe) não envia vendas; com o BTC caindo,
# não envia compras. As altcoins andam junto com o BTC.
BTC_FILTER = True

# True = encerra tudo no fim da sessão (05:00 de Brasília): a posição aberta fecha a mercado, mesmo após o TP1.
# Nas duas primeiras semanas, fechar às 05:00 rendeu mais do que segurar.
CLOSE_AT_SESSION_END = True


# Stop máximo (% do preço). Acima disso a moeda é volátil demais (sujeita a manipulação) e o sinal não sai.
MAX_STOP_PCT = 8.0


def load_env_file(path):
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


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


def _floats(name, default):
    value = _str(name)
    if not value:
        return list(default)
    try:
        return [float(x) for x in value.split(",") if x.strip()]
    except ValueError:
        return list(default)


@dataclass
class Config:
    # Alertas
    telegram_token: str = ""
    telegram_chat_id: str = ""
    display_tz: str = "America/Sao_Paulo"

    # Universo de moedas
    mexc_top: int = 100
    mexc_ranking: str = "gainers"  # gainers | movers | volume
    okx_top: int = 300
    min_volume_usdt: float = 2_000_000
    exchange_priority: list = field(default_factory=lambda: ["OKX", "MEXC"])
    universe_refresh_min: int = 60

    # Sessão asiática (horas UTC) e horário do plano
    asia_start_hour: int = 0
    asia_end_hour: int = 8
    plan_hour_utc: int = 22

    # Estratégia (velas de 1h)
    candles: int = 300
    asia_lookback_days: int = 7
    min_asia_range_pct: float = 0.8
    max_stop_pct: float = 8.0
    reach_min: float = 0.3
    reach_max: float = 0.9
    compression_hours: int = 6
    compression_max: float = 0.5
    tp_r_multiples: list = field(default_factory=lambda: [1.0, 2.0, 3.0])
    tp_count: int = 2
    min_rr_tp2: float = 1.5
    min_score: int = 60

    # Controle
    max_plans: int = 10
    max_leverage: int = 20
    risk_usdt: float = 1.0
    repeat_penalty: int = 10
    max_same_direction: int = 6
    btc_filter: bool = True
    close_at_session_end: bool = True
    report_weekday: int = 6     # 6 = domingo
    report_hour_utc: int = 12   # 12 UTC = 09h em Brasília
    extra_block: set = field(default_factory=set)
    track_hours: int = 24
    move_stop_to_entry: bool = True
    plan_now_on_start: bool = False
    close_delay_sec: int = 20
    state_file: Path = BASE_DIR / "state.json"


def load_config():
    # token, chat_id, Gmail e senha de app (preenchido uma vez no servidor): na pasta do robô ou em credenciais/
    load_env_file(BASE_DIR / "credenciais_asia.txt")
    load_env_file(BASE_DIR / "credenciais" / "credenciais_asia.txt")
    load_env_file(BASE_DIR / ".env")
    priority = [x.strip().upper() for x in _str("EXCHANGE_PRIORITY", "OKX,MEXC").split(",") if x.strip()]
    return Config(
        telegram_token=_str("TELEGRAM_TOKEN") or _filled(TELEGRAM_TOKEN),
        telegram_chat_id=_str("TELEGRAM_CHAT_ID") or _filled(TELEGRAM_CHAT_ID),
        display_tz=_str("DISPLAY_TZ", "America/Sao_Paulo"),
        mexc_top=_int("MEXC_TOP", 100),
        mexc_ranking=_str("MEXC_RANKING", "gainers").lower(),
        okx_top=_int("OKX_TOP", 300),
        min_volume_usdt=_float("MIN_VOLUME_USDT", 2_000_000),
        exchange_priority=priority or ["OKX", "MEXC"],
        universe_refresh_min=_int("UNIVERSE_REFRESH_MIN", 60),
        asia_start_hour=_int("ASIA_START_HOUR", 0) % 24,
        asia_end_hour=_int("ASIA_END_HOUR", 8) % 24,
        plan_hour_utc=_int("PLAN_HOUR_UTC", 22) % 24,
        candles=min(300, max(220, _int("CANDLES", 300))),
        asia_lookback_days=max(3, _int("ASIA_LOOKBACK_DAYS", 7)),
        min_asia_range_pct=_float("MIN_ASIA_RANGE_PCT", 0.8),
        max_stop_pct=_float("MAX_STOP_PCT", MAX_STOP_PCT),
        reach_min=_float("REACH_MIN", 0.3),
        reach_max=_float("REACH_MAX", 0.9),
        compression_hours=max(3, _int("COMPRESSION_HOURS", 6)),
        compression_max=_float("COMPRESSION_MAX", 0.5),
        tp_r_multiples=_floats("TP_R_MULTIPLES", [1.0, 2.0, 3.0])[:3] or [1.0, 2.0, 3.0],
        min_rr_tp2=_float("MIN_RR_TP2", 1.5),
        tp_count=min(3, max(1, _int("TP_COUNT", TP_COUNT))),
        min_score=_int("MIN_SCORE", 60),
        max_plans=_int("MAX_PLANS", 10),
        max_leverage=max(1, _int("MAX_LEVERAGE", MAX_LEVERAGE)),
        risk_usdt=max(0.0, _float("RISK_USDT", RISK_USDT)),
        max_same_direction=max(1, _int("MAX_SAME_DIRECTION", MAX_SAME_DIRECTION)),
        btc_filter=_bool("BTC_FILTER", BTC_FILTER),
        close_at_session_end=_bool("CLOSE_AT_SESSION_END", CLOSE_AT_SESSION_END),
        repeat_penalty=max(0, _int("REPEAT_PENALTY", REPEAT_PENALTY)),
        report_weekday=_int("REPORT_WEEKDAY", 6) % 7,
        report_hour_utc=_int("REPORT_HOUR_UTC", 12) % 24,
        extra_block={x.strip().upper() for x in EXTRA_BLOCKLIST + _str("EXTRA_BLOCKLIST").split(",") if x.strip()},
        track_hours=_int("TRACK_HOURS", 24),
        move_stop_to_entry=_bool("MOVE_STOP_TO_ENTRY", True),
        plan_now_on_start=_bool("PLAN_NOW_ON_START", PLAN_NOW_ON_START),
        close_delay_sec=_int("CLOSE_DELAY_SEC", 20),
        state_file=Path(_str("STATE_FILE") or BASE_DIR / "state.json"),
    )

# ======================================================================
# EXCHANGES
# ======================================================================
# Clientes REST públicos (sem chave) dos futuros USDT-M de OKX e MEXC.
#
# Todos devolvem:
#   - top_markets(limit) -> lista de Market ordenada pelo critério de ranking
#   - candles(symbol, limit, interval) -> velas ("15m" ou "1h") em ordem crescente:
#         (open_time_ms, open, high, low, close, volume)
log = logging.getLogger("robo_asia.exchanges")

INTERVAL_MS = 15 * 60 * 1000
HOUR_MS = 60 * 60 * 1000
INTERVALS = {"15m": INTERVAL_MS, "1h": HOUR_MS}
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
        bar = {"15m": "15m", "1h": "1H"}[interval]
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
        end = int(time.time())
        start = end - limit * INTERVALS[interval] // 1000
        params = {"interval": {"15m": "Min15", "1h": "Min60"}[interval], "start": start, "end": end}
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
# Plano de ordens pendentes para a sessão asiática (velas de 1h, horários em UTC).
#
# O robô roda ANTES da sessão (padrão 22:00 UTC) e devolve ordens para deixar
# programadas na corretora. Elas devem executar durante a Ásia (00:00-08:00 UTC)
# e são canceladas se não executarem até o fim da sessão.
#
# A referência de "alcance" é o RANGE ASIÁTICO MÉDIO dos últimos dias: a entrada
# fica longe o bastante do preço para não executar antes da hora, mas perto o
# bastante para a Ásia (que costuma caçar a liquidez dos extremos do dia) chegar.
#
# Só opera a favor da tendência de 1h: preço e EMA50 do mesmo lado da EMA200,
# EMA50 afastada da EMA200 (>= 0,5 ATR) e inclinada a favor.
#
# Setup LIMITE - compra/venda limitada na liquidez (pullback)
#   * níveis candidatos: mínima/máxima das últimas 24h, extremos da Ásia anterior,
#     topos/fundos de swing das últimas 48h e a EMA50;
#   * vale o nível mais próximo do preço que esteja entre REACH_MIN e REACH_MAX
#     vezes o range asiático médio; outros níveis colados nele contam como confluência.
#   Ordem: BUY LIMIT um pouco além do nível (onde ficam os stops dos outros).
#   Stop: max(1,2 ATR, 30% do range asiático). Alvos: preço atual, extremo
#   oposto das 24h e extensão; só sai se o TP2 pagar >= MIN_RR_TP2.
#
# Setup ROMPIMENTO - ordem stop acima/abaixo de uma consolidação
#   * as últimas COMPRESSION_HOURS velas formam uma caixa estreita
#     (<= COMPRESSION_MAX x range asiático médio), com o preço na metade
#     da caixa a favor da tendência.
#   Ordem: BUY STOP acima da caixa. Stop: abaixo da caixa (entre 1 e 2,5 ATR).
#   Alvos: 1R / 2R / 3R.
T, O, H, L, C, V = range(6)
DAY_MS = 86_400_000

ORDER_TYPES = {("LONG", "LIMITE"): "BUY LIMIT", ("SHORT", "LIMITE"): "SELL LIMIT",
               ("LONG", "ROMPIMENTO"): "BUY STOP", ("SHORT", "ROMPIMENTO"): "SELL STOP"}


@dataclass
class Signal:
    direction: str          # LONG | SHORT
    setup: str              # LIMITE | ROMPIMENTO
    entry: float
    stop: float
    tps: list
    last_price: float
    score: int = 0
    details: dict = field(default_factory=dict)

    @property
    def order_type(self):
        return ORDER_TYPES[(self.direction, self.setup)]

    @property
    def fill_side(self):
        """'below' = executa quando o preço desce até a entrada; 'above' = quando sobe."""
        return "below" if self.order_type in ("BUY LIMIT", "SELL STOP") else "above"

    @property
    def risk(self):
        return abs(self.entry - self.stop)

    def rr(self, tp):
        return abs(tp - self.entry) / self.risk if self.risk else 0.0


# ---------------------------------------------------------------- indicadores

def sma(values, period):
    out = [None] * len(values)
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= period:
            total -= values[i - period]
        if i >= period - 1:
            out[i] = total / period
    return out


def ema(values, period):
    out = [None] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(closes, period=14):
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains += max(delta, 0)
        losses += max(-delta, 0)
    avg_gain, avg_loss = gains / period, losses / period
    for i in range(period, len(closes)):
        if i > period:
            delta = closes[i] - closes[i - 1]
            avg_gain = (avg_gain * (period - 1) + max(delta, 0)) / period
            avg_loss = (avg_loss * (period - 1) + max(-delta, 0)) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def atr(candles, period=14):
    out = [None] * len(candles)
    if len(candles) <= period:
        return out
    trs = [candles[0][H] - candles[0][L]]
    for prev, cur in zip(candles, candles[1:]):
        trs.append(max(cur[H] - cur[L], abs(cur[H] - prev[C]), abs(cur[L] - prev[C])))
    value = sum(trs[1:period + 1]) / period
    out[period] = value
    for i in range(period + 1, len(candles)):
        value = (value * (period - 1) + trs[i]) / period
        out[i] = value
    return out


# ------------------------------------------------------------------ análise

def asia_ranges(candles, session_start_ms, cfg):
    """Ranges (máx - mín) das sessões asiáticas anteriores, da mais recente para a mais antiga."""
    hours = (cfg.asia_end_hour - cfg.asia_start_hour) % 24 or 24
    ranges = []
    for k in range(1, cfg.asia_lookback_days + 1):
        start = session_start_ms - k * DAY_MS
        session = [c for c in candles if start <= c[T] < start + hours * HOUR_MS]
        if len(session) >= hours * 0.75:
            ranges.append((max(c[H] for c in session), min(c[L] for c in session)))
    return ranges


def swing_points(candles, side, width=2):
    points = []
    for i in range(width, len(candles) - width):
        window = candles[i - width:i + width + 1]
        if side == "low" and candles[i][L] == min(c[L] for c in window):
            points.append(candles[i][L])
        if side == "high" and candles[i][H] == max(c[H] for c in window):
            points.append(candles[i][H])
    return points


def _structural_targets(entry, risk, targets, direction, cfg):
    sign = 1 if direction == "LONG" else -1
    tps = sorted((t for t in targets if (t - entry) * sign >= 0.8 * risk), key=lambda t: t * sign)
    for m in cfg.tp_r_multiples + [4.0, 5.0]:
        if len(tps) >= 3:
            break
        candidate = entry + sign * m * risk
        if (candidate - (tps[-1] if tps else entry)) * sign > 0.3 * risk:
            tps.append(candidate)
    return tps[:3]


def plan(candles, session_start_ms, cfg):
    """Analisa velas de 1h fechadas antes da sessão e devolve o melhor Signal (ou None)."""
    if len(candles) < 210:
        return None
    ranges = asia_ranges(candles, session_start_ms, cfg)
    if len(ranges) < 3:
        return None
    price = candles[-1][C]
    avg_asia = sum(h - l for h, l in ranges) / len(ranges)
    asia_pct = avg_asia / price * 100
    if asia_pct < cfg.min_asia_range_pct:
        return None  # moeda parada na Ásia: não paga taxas nem risco

    closes = [c[C] for c in candles]
    ema50_series = ema(closes, 50)
    ema50, ema50_prev, ema200 = ema50_series[-1], ema50_series[-6], ema(closes, 200)[-1]
    a = atr(candles)[-1]
    r = rsi(closes)[-1]
    if None in (ema50, ema50_prev, ema200, a, r) or a <= 0:
        return None
    separated = abs(ema50 - ema200) >= 0.5 * a  # tendência de verdade, não EMAs emboladas
    if separated and price > ema200 and ema50 > ema200 and ema50 > ema50_prev:
        direction = "LONG"
    elif separated and price < ema200 and ema50 < ema200 and ema50 < ema50_prev:
        direction = "SHORT"
    else:
        return None

    day = candles[-24:]
    ctx = dict(price=price, avg_asia=avg_asia, asia_pct=asia_pct, atr=a, rsi=r, ema50=ema50, ema200=ema200,
               trend_atr=abs(ema50 - ema200) / a, high24=max(c[H] for c in day), low24=min(c[L] for c in day),
               prev_asia_high=ranges[0][0], prev_asia_low=ranges[0][1])
    # Stop largo demais (moeda volátil, sujeita a manipulação) fica de fora: pede alavancagem quase nula.
    options = [s for s in (_limit(candles, direction, ctx, cfg), _breakout(candles, direction, ctx, cfg))
               if s and s.risk / s.entry * 100 <= cfg.max_stop_pct]
    for s in options:
        s.details.update(ctx)
        s.score = score_signal(s)
    best = max(options, key=lambda s: s.score, default=None)
    if best:
        best.tps = best.tps[:cfg.tp_count]
    return best


def _limit(candles, direction, x, cfg):
    sign = 1 if direction == "LONG" else -1          # LONG compra abaixo do preço
    price, a, avg = x["price"], x["atr"], x["avg_asia"]
    recent = candles[-48:]
    if direction == "LONG":
        levels = [x["low24"], x["prev_asia_low"], x["ema50"]] + swing_points(recent, "low")
    else:
        levels = [x["high24"], x["prev_asia_high"], x["ema50"]] + swing_points(recent, "high")
    reachable = [lvl for lvl in levels if cfg.reach_min * avg <= (price - lvl) * sign <= cfg.reach_max * avg]
    if not reachable:
        return None
    level = max(reachable, key=lambda lvl: lvl * sign)  # o mais próximo do preço
    confluence = sum(1 for lvl in levels if abs(lvl - level) <= 0.25 * a) - 1

    entry = level - sign * 0.1 * a
    risk = max(1.2 * a, 0.3 * avg)
    stop = entry - sign * risk
    far_side = x["high24"] if direction == "LONG" else x["low24"]
    tps = _structural_targets(entry, risk, [price, far_side, far_side + sign * 0.5 * avg], direction, cfg)
    signal = Signal(direction, "LIMITE", entry, stop, tps, price)
    signal.details["confluence"] = confluence
    signal.details["level"] = level
    return signal if signal.rr(tps[1]) >= cfg.min_rr_tp2 else None


def _breakout(candles, direction, x, cfg):
    box = candles[-cfg.compression_hours:]
    hi, lo = max(c[H] for c in box), min(c[L] for c in box)
    width, price, a = hi - lo, x["price"], x["atr"]
    if not 0.3 * a <= width <= cfg.compression_max * x["avg_asia"]:
        return None
    mid = (hi + lo) / 2
    if (price - mid) * (1 if direction == "LONG" else -1) < 0:
        return None  # preço na metade errada da caixa
    if direction == "LONG":
        entry = hi + 0.1 * a
        risk = min(max(entry - (lo - 0.1 * a), 1.0 * a), 2.5 * a)
        stop = entry - risk
    else:
        entry = lo - 0.1 * a
        risk = min(max((hi + 0.1 * a) - entry, 1.0 * a), 2.5 * a)
        stop = entry + risk
    if abs(entry - price) < 0.2 * a:
        return None  # colado no preço: executaria antes da sessão
    sign = 1 if direction == "LONG" else -1
    tps = [entry + sign * m * risk for m in cfg.tp_r_multiples]
    signal = Signal(direction, "ROMPIMENTO", entry, stop, tps, price)
    signal.details.update(box_high=hi, box_low=lo, box_ratio=width / x["avg_asia"])
    return signal


# ------------------------------------------------------------------ ranking

def score_signal(signal):
    d = signal.details
    points = 45
    points += 10 if d["trend_atr"] >= 1 else 5                          # força da tendência
    if signal.setup == "LIMITE":
        points += min(d["confluence"], 2) * 5                            # níveis coincidentes
    else:
        points += 10 if d["box_ratio"] <= 0.35 else 5 if d["box_ratio"] <= 0.5 else 0
    points += 5 if signal.rr(signal.tps[1]) >= 2 else 0
    points += 5 if signal.rr(signal.tps[2]) >= 3 else 0
    if 1.0 <= d["asia_pct"] <= 6.0:
        points += 5                                                      # Ásia anda o suficiente
    if (signal.direction == "LONG" and d["rsi"] > 75) or (signal.direction == "SHORT" and d["rsi"] < 25):
        points -= 10                                                     # esticado demais
    return points


def btc_bias(candles, period=21, slope=4):
    """Direção de curto prazo do BTC no 1h: 'UP', 'DOWN' ou 'NEUTRO'.

    UP: fecha acima da EMA21 e a EMA21 sobe nas últimas `slope` velas; DOWN: o inverso.
    """
    if len(candles) < period + slope + 1:
        return "NEUTRO"
    closes = [c[C] for c in candles]
    e = ema(closes, period)
    if closes[-1] > e[-1] and e[-1] > e[-1 - slope]:
        return "UP"
    if closes[-1] < e[-1] and e[-1] < e[-1 - slope]:
        return "DOWN"
    return "NEUTRO"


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


def add_liquidity_score(signal, quote_volume, repeated=False, repeat_penalty=10):
    """Liquidez soma pouco (até +5) para a nota refletir o setup, não o tamanho da moeda.

    repeated: a moeda já estava no plano da sessão anterior; perde repeat_penalty pontos.
    """
    if quote_volume >= 100_000_000:
        signal.score += 5
    elif quote_volume >= 20_000_000:
        signal.score += 3
    elif quote_volume >= 5_000_000:
        signal.score += 1
    if repeated:
        signal.score -= repeat_penalty
        signal.details["repeated"] = True
    signal.score = int(max(0, min(100, signal.score)))


# ------------------------------------------------------------------ horários

def session_window(now_ms, cfg):
    """Início e fim (ms) da sessão asiática mais recente que começou até now_ms."""
    duration_h = (cfg.asia_end_hour - cfg.asia_start_hour) % 24 or 24
    start = now_ms - now_ms % DAY_MS + cfg.asia_start_hour * HOUR_MS
    if start > now_ms:
        start -= DAY_MS
    return start, start + duration_h * HOUR_MS


def next_session(now_ms, cfg):
    """(início, fim) da próxima sessão que ainda não começou."""
    start, end = session_window(now_ms, cfg)
    return start + DAY_MS, end + DAY_MS


def plan_time(session_start_ms, cfg):
    """Momento em que o plano da sessão é montado e enviado."""
    lead_h = (cfg.asia_start_hour - cfg.plan_hour_utc) % 24 or 24
    return session_start_ms - lead_h * HOUR_MS

# ======================================================================
# TRACKER
# ======================================================================
# Persistência do estado e acompanhamento das ordens planejadas (execução, TPs, stop).
log = logging.getLogger("robo_asia.tracker")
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


def advance(trade, candles, track_hours, move_stop_to_entry=True, close_at_checkpoint=False):
    """Processa velas de 15m fechadas novas e devolve eventos [(evento, preço, ts_ms)].

    A ordem pode executar desde o envio do plano (se o usuário já a deixou na
    corretora) até o fim da sessão. Quando a mesma vela toca stop e alvo,
    assume o stop (postura conservadora). Com close_at_checkpoint, a posição ainda
    aberta no checkpoint (fim da sessão) é encerrada na abertura dessa vela.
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
            if close_at_checkpoint:
                _close(trade, "FIM_SESSAO", c[O])
                events.append(("FIM_SESSAO", c[O], c[T]))
                break

        if trade["status"] == "PENDENTE":
            if c[T] >= trade["valid_until_ms"]:
                _close(trade, "EXPIRADO")
                events.append(("EXPIRADO", None, c[T]))
                break
            if not (c[L] <= trade["entry"] if trade["fill_side"] == "below" else c[H] >= trade["entry"]):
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
        if close_ts >= trade["filled_ms"] + track_hours * 3_600_000:
            _close(trade, "TEMPO", c[C])
            events.append(("TEMPO", c[C], close_ts))
            break
    return events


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
        "<b>Por score</b>",
    ]
    for _, label in SCORE_BUCKETS:
        bucket = [r for t, r in closed if score_bucket(t["score"]) == label]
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
# ALERTS
# ======================================================================
# Envio de alertas pelo Telegram.
log = logging.getLogger("robo_asia.alerts")


SETUP_LABEL = {
    "LIMITE": "Ordem limitada na liquidez (pullback a favor da tendência)",
    "ROMPIMENTO": "Ordem stop no rompimento da consolidação",
}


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
    def window(self, start_ms, end_ms):
        return f"{self.clock.fmt(start_ms)} → {self.clock.fmt(end_ms)}"

    def plan_header(self, session_start_ms, session_end_ms, count, scanned, btc="NEUTRO"):
        btc_line = ""
        if self.cfg.btc_filter:
            btc_line = "\n" + {"UP": "₿ BTC subindo no 1h: só compras hoje.",
                               "DOWN": "₿ BTC caindo no 1h: só vendas hoje."}.get(btc, "₿ BTC sem direção clara no 1h: compras e vendas.")
        if not count:
            return (f"📋 <b>ROBÔ ÁSIA</b> — plano da sessão\n🕒 {self.window(session_start_ms, session_end_ms)}{btc_line}\n\n"
                    f"Nenhuma operação com qualidade suficiente hoje ({scanned} moedas analisadas).")
        end = self.clock.fmt(session_end_ms)
        close = (f"\n🔔 Às {end} feche as posições que ainda estiverem abertas, mesmo depois do TP1."
                 if self.cfg.close_at_session_end else "")
        return (f"📋 <b>ROBÔ ÁSIA</b> — plano da sessão asiática\n🕒 {self.window(session_start_ms, session_end_ms)}{btc_line}\n\n"
                f"{count} ordem(ns) para deixar programada(s), entre {scanned} moedas analisadas.\n"
                "Coloque cada ordem com stop e alvos já anexados (TP/SL) e cancele as que não "
                f"executarem até {end}.{close}")

    def order_message(self, n, market, signal, session_end_ms):
        e = ref = signal.entry
        d = signal.details
        side = "🟢 LONG" if signal.direction == "LONG" else "🔴 SHORT"
        dist = pct(e, signal.last_price)
        risk = self.cfg.risk_usdt
        lev = suggested_leverage(signal, self.cfg.max_leverage)
        lines = [
            f"<b>{n}. #{html.escape(market.pair)}</b> — {side} • {market.exchange} Futuros",
            f"Setup: {SETUP_LABEL[signal.setup]}",
            "",
            f"📌 <b>Ordem: {signal.order_type}</b> em <code>{price(e, ref)}</code>",
            f"🛑 <b>Stop:</b> <code>{price(signal.stop, ref)}</code> ({pct(signal.stop, e):+.2f}%"
            + (f" • −{usdt(risk)} USDT)" if risk else ")"),
        ]
        for i, tp in enumerate(signal.tps, 1):
            gain = f" • +{usdt(risk * signal.rr(tp))} USDT" if risk else ""
            lines.append(f"✅ <b>TP{i}:</b> <code>{price(tp, ref)}</code> ({pct(tp, e):+.2f}% • {signal.rr(tp):.1f}R{gain})")
        lines += mexc_line(e, signal.stop, signal.tps)
        lines.append(f"⚙️ <b>Alavancagem máx.:</b> {lev}x (isolada; acima disso a liquidação chega antes do stop)")
        lines += self.position_lines(market, signal, lev)
        lines += [
            "",
            f"📍 Preço agora: <code>{price(signal.last_price, ref)}</code> (entrada a {dist:+.2f}%)",
            f"📏 Range asiático médio: {d['asia_pct']:.2f}% • ATR 1h {d['atr'] / e * 100:.2f}%",
        ]
        if signal.setup == "LIMITE":
            extra = f" • {d['confluence'] + 1} níveis coincidentes" if d["confluence"] else ""
            lines.append(f"🧲 Nível de liquidez: <code>{price(d['level'], ref)}</code>{extra}")
        else:
            lines.append(f"📦 Consolidação: {price(d['box_low'], ref)} – {price(d['box_high'], ref)}")
        lines += [
            f"📊 Score {signal.score}/100{' (repetida da sessão anterior: −' + str(self.cfg.repeat_penalty) + ')' if d.get('repeated') else ''}"
            f" • RSI 1h {d['rsi']:.0f} • Vol 24h {market.quote_volume / 1e6:,.0f}M USDT",
            f"⌛ Cancelar se não executar até {self.clock.fmt(session_end_ms)}."
            + (f" Se executar, fechar até {self.clock.fmt(session_end_ms)}." if self.cfg.close_at_session_end else ""),
        ]
        if self.cfg.move_stop_to_entry:
            lines.append("Gestão: parcial no TP1 e stop para a entrada.")
        return "\n".join(lines)

    def plan_footer(self):
        return ("ℹ️ O robô acompanha as ordens e avisa execução, TPs, stop e cancelamento.\n"
                "<i>Alerta informativo, não é recomendação de investimento.</i>")

    def position_lines(self, market, signal, lev):
        """Tamanho da posição e margem para arriscar RISK_USDT no stop."""
        if not self.cfg.risk_usdt:
            return []
        p = position_plan(signal, self.cfg.risk_usdt, lev)
        coin = html.escape(market.pair.removesuffix("USDT"))
        return [f"💰 <b>Posição:</b> {usdt(p['size_usdt'])} USDT ({amount(p['qty'])} {coin}) • "
                f"margem {usdt(p['margin'])} USDT a {lev}x",
                f"<i>Risco de {usdt(self.cfg.risk_usdt)} USDT no stop; valores sem taxas.</i>"]

    def event_message(self, trade, event, level, ts_ms):
        e = ref = trade["entry"]
        if event == "ENTRADA":
            text = f"📥 {trade['order_type']} executada em <code>{price(e, ref)}</code>"
            if trade.get("early_fill"):
                text += "\n⚠️ Executou antes da sessão asiática."
        elif event == "FIM_SESSAO":
            text = (f"🔔 <b>Fim da sessão: feche a posição a mercado</b> (~<code>{price(level, ref)}</code>, "
                    f"{pct(level, e):+.2f}%)" + (f" • TPs {trade['tp_hits']}/{len(trade['tps'])}" if trade["tp_hits"] else ""))
        elif event == "EXPIRADO":
            text = f"⌛ {trade['order_type']} em <code>{price(e, ref)}</code> não executou na sessão. Cancele a ordem."
        else:
            # O número do alvo vem do próprio preço: quando dois TPs batem na mesma vela, as
            # mensagens são montadas depois que tp_hits já contou os dois.
            n = trade["tps"].index(level) + 1 if event == "TP" and level in trade["tps"] else trade["tp_hits"]
            label = {"TP": f"✅ TP{n} atingido", "STOP": "🛑 Stop atingido",
                     "BREAKEVEN": "⚖️ Saída no zero a zero (após TP)", "TEMPO": "⏱ Encerrado por tempo"}[event]
            text = f"{label} em <code>{price(level, ref)}</code> ({pct(level, e):+.2f}%)"
            if event == "TP" and n == 1 and self.cfg.move_stop_to_entry:
                text += "\nStop movido para a entrada."
        return (f"<b>ROBÔ ÁSIA</b> • #{html.escape(trade['pair'])} {trade['direction']} ({trade['exchange']})\n"
                f"{text}\n⏰ {self.clock.fmt(ts_ms)}")

    def summary_message(self, session_key, trades):
        if not trades:
            return f"🌏 <b>ROBÔ ÁSIA</b> — resumo da sessão {session_key}\nNenhuma ordem planejada para esta sessão."
        stats = {"tp": 0, "stop": 0, "expired": 0, "running": 0, "closed": 0, "other": 0}
        for t in trades:
            if t["status"] != "ENCERRADO":
                stats["running"] += 1
            elif t["tp_hits"] > 0:
                stats["tp"] += 1
            elif t["result"] == "STOP":
                stats["stop"] += 1
            elif t["result"] == "EXPIRADO":
                stats["expired"] += 1
            elif t["result"] == "FIM_SESSAO":
                stats["closed"] += 1
            else:
                stats["other"] += 1
        lines = [f"🌏 <b>ROBÔ ÁSIA</b> — resumo da sessão {session_key}",
                 f"Ordens: {len(trades)} • Com TP: {stats['tp']} • Stop: {stats['stop']} • "
                 f"Não executadas: {stats['expired']}"
                 + (f" • Fechadas às 05:00: {stats['closed']}" if stats["closed"] else "")
                 + f" • Em andamento: {stats['running']}", ""]
        for t in trades:
            tag = {"FIM_SESSAO": "FECHADA NO FIM DA SESSÃO"}.get(t["result"], t["result"] or t["status"])
            lines.append(f"• {html.escape(t['pair'])} {t.get('order_type', t['direction'])} ({t['exchange']}) — {tag}"
                         + (f" • TPs {t['tp_hits']}/{len(t['tps'])}" if t["tp_hits"] else ""))
        still_open = [t for t in trades if t["status"] == "ATIVO"]
        if still_open:
            names = ", ".join(f"{html.escape(t['pair'])} {t['direction']}" for t in still_open)
            lines += ["", f"⚠️ <b>Sessão asiática encerrada com {len(still_open)} posição(ões) aberta(s):</b> {names}.",
                      "Feche agora: a estratégia vale só para a Ásia." if self.cfg.close_at_session_end else
                      "A estratégia vale para a Ásia; com Londres e Nova York abrindo, avalie fechar "
                      "ou proteger no zero a zero (stop na entrada)."]
        return "\n".join(lines)

# ======================================================================
# MAIN
# ======================================================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout, force=True)
log = logging.getLogger("robo_asia")


def now_ms():
    return int(time.time() * 1000)


def session_key(start_ms):
    return datetime.fromtimestamp(start_ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def pick_balanced(ranked, limit, max_same_direction):
    """Os melhores sinais, sem passar de max_same_direction no mesmo lado."""
    picked, per_side = [], {}
    for market, signal in ranked:
        if len(picked) >= limit:
            break
        if per_side.get(signal.direction, 0) >= max_same_direction:
            log.info("%s %s fora do plano: já há %d ordens %s", market.exchange, market.pair,
                     max_same_direction, signal.direction)
            continue
        per_side[signal.direction] = per_side.get(signal.direction, 0) + 1
        picked.append((market, signal))
    return picked


class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.exchanges = build_exchanges(cfg)
        self.notifier = Notifier(cfg)
        self.state = State(cfg.state_file)
        self.universe = []
        self.universe_at = 0

    # ------------------------------------------------------------ universo
    def refresh_universe(self, force=False):
        if not force and self.universe and now_ms() - self.universe_at < self.cfg.universe_refresh_min * 60_000:
            return
        limits = {"OKX": self.cfg.okx_top, "MEXC": self.cfg.mexc_top}
        per_exchange = {}
        for name, exchange in self.exchanges.items():
            if limits.get(name, 0) <= 0:
                continue
            try:
                per_exchange[name] = exchange.top_markets(limits[name], self.cfg.min_volume_usdt)
                log.info("%s: %d mercados no universo", name, len(per_exchange[name]))
                if exchange.excluded:
                    log.info("%s: %d contratos não-cripto ignorados: %s", name, len(exchange.excluded),
                             ", ".join(sorted(set(exchange.excluded))[:60]))
            except ExchangeError as exc:
                log.error("%s: falha ao montar universo: %s", name, exc)
        # Mesma moeda em várias corretoras (pelo nome ou pelo preço): analisa só uma vez,
        # na de maior prioridade.
        seen, universe = set(), []
        order = self.cfg.exchange_priority + [n for n in per_exchange if n not in self.cfg.exchange_priority]
        for name in order:
            for market in per_exchange.get(name, []):
                if market.base in seen:
                    continue
                twin = next((u for u in universe if same_asset(market, u)), None)
                if twin:
                    log.info("%s %s é a mesma moeda que %s %s (preço); ignorada", market.exchange,
                             market.pair, twin.exchange, twin.pair)
                    continue
                seen.add(market.base)
                universe.append(market)
        if universe:
            self.universe, self.universe_at = universe, now_ms()
        log.info("Universo total: %d moedas únicas", len(self.universe))

    # ------------------------------------------------------------ plano
    def _map_markets(self, markets, func):
        """Executa func(market) em paralelo, respeitando o limite de cada corretora."""
        results, errors = [], 0
        # Intercala as corretoras para que o limite de uma não segure as outras.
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
                except Exception as exc:  # um ativo com erro não derruba a varredura
                    errors += 1
                    log.debug("%s %s: %s", futures[future].exchange, futures[future].symbol, exc)
        return results, errors

    def btc_direction(self, created):
        """Direção de curto prazo do BTC no 1h; NEUTRO se não conseguir ler."""
        for name, symbol in (("OKX", "BTC-USDT-SWAP"), ("MEXC", "BTC_USDT")):
            if name not in self.exchanges:
                continue
            try:
                candles = closed_only(self.exchanges[name].candles(symbol, 100, "1h"), created, HOUR_MS)
                return btc_bias(candles)
            except Exception as exc:  # sem o BTC, segue sem o filtro
                log.warning("BTC (%s): %s", name, exc)
        return "NEUTRO"

    def make_plan(self, session_start, session_end, register=True):
        """Analisa o universo e envia as ordens para a sessão que começa em session_start."""
        self.refresh_universe(force=True)
        if not self.universe:
            log.warning("Universo vazio; plano cancelado")
            return False
        created = now_ms()
        previous = {t["base"] for t in self.state.session_trades(session_key(session_start - 86_400_000))}
        btc = self.btc_direction(created) if self.cfg.btc_filter else "NEUTRO"
        blocked = {"UP": {"SHORT"}, "DOWN": {"LONG"}}.get(btc, set())

        def evaluate(market):
            candles = self.exchanges[market.exchange].candles(market.symbol, self.cfg.candles, "1h")
            candles = closed_only(candles, created, HOUR_MS)
            if not candles or created - candles[-1][0] > 3 * HOUR_MS:
                return None  # dado defasado
            signal = plan(candles, session_start, self.cfg)
            if signal and signal.direction in blocked:
                return None  # contra o BTC
            if signal:
                add_liquidity_score(signal, market.quote_volume, market.base in previous, self.cfg.repeat_penalty)
            return signal

        started = time.time()
        found, errors = self._map_markets(self.universe, evaluate)
        log.info("Plano: %d moedas em %.0fs, BTC %s, %d candidatos, %d erros",
                 len(self.universe), time.time() - started, btc, len(found), errors)
        found = pick_balanced(sorted(((m, s) for m, s in found if s.score >= self.cfg.min_score),
                                     key=lambda item: item[1].score, reverse=True),
                              self.cfg.max_plans, self.cfg.max_same_direction)

        key = session_key(session_start)
        notifier = self.notifier
        notifier.send(notifier.plan_header(session_start, session_end, len(found), len(self.universe), btc))
        slot = created - created % INTERVAL_MS
        for n, (market, signal) in enumerate(found, 1):
            log.info("ORDEM %s %s %s %.8g score=%d", market.exchange, market.pair, signal.order_type,
                     signal.entry, signal.score)
            if notifier.send(notifier.order_message(n, market, signal, session_end)) and register:
                self.state.add(new_trade(market, signal, key, slot, session_start, session_end,
                                         self.cfg.risk_usdt, checkpoint_ms=session_end))
        if found:
            notifier.send(notifier.plan_footer())
        if register:
            self.state.data["plans"].append(key)
        self.state.save()
        return True

    # ------------------------------------------------------------ acompanhamento
    def track(self):
        trades = self.state.open_trades()
        if not trades:
            return

        def fetch(ref):
            candles = self.exchanges[ref.exchange].candles(ref.symbol, 100)
            return closed_only(candles, now_ms())

        refs = [SimpleNamespace(exchange=t["exchange"], symbol=t["symbol"], trade=t) for t in trades]
        results, errors = self._map_markets(refs, fetch)
        for ref, candles in results:
            trade = ref.trade
            for event, level, ts in advance(trade, candles, self.cfg.track_hours, self.cfg.move_stop_to_entry,
                                            self.cfg.close_at_session_end):
                self.notifier.send(self.notifier.event_message(trade, event, level, ts))
            climax_watch(self.exchanges[ref.exchange], trade, now_ms(), CLIMAX_TF, INTERVALS[CLIMAX_TF],
                         "<b>ROBÔ ÁSIA</b>", self.notifier.send)
        if errors:
            log.warning("Acompanhamento: %d ativos sem dados neste ciclo", errors)
        self.state.save()

    # ------------------------------------------------------------ ciclo
    def cycle(self):
        now = now_ms()
        try:
            self.track()
        except Exception:
            log.exception("Erro no acompanhamento")

        # Plano da próxima sessão, uma vez, entre o horário do plano e o início da sessão.
        start, end = next_session(now, self.cfg)
        key = session_key(start)
        if plan_time(start, self.cfg) <= now < start and key not in self.state.data["plans"]:
            try:
                self.make_plan(start, end)
            except Exception:
                log.exception("Erro ao montar o plano")
        elif key not in self.state.data["plans"]:
            log.info("Próximo plano: %s", self.notifier.clock.fmt(plan_time(start, self.cfg)))

        # Resumo da última sessão encerrada, uma única vez. Espera a primeira vela de 15m
        # depois do fim da sessão para os cancelamentos já entrarem na conta.
        done_start, done_end = session_window(now, self.cfg)
        if now < done_end + INTERVAL_MS:
            done_start, done_end = done_start - 86_400_000, done_end - 86_400_000
        done_key = session_key(done_start)
        if done_key not in self.state.data["summaries"]:
            trades = self.state.session_trades(done_key)
            if trades:
                self.notifier.send(self.notifier.summary_message(done_key, trades))
            self.state.data["summaries"].append(done_key)
            self.state.save()

        self.weekly_report()

    def weekly_report(self, force=False):
        """Relatório de desempenho uma vez por semana (padrão: domingo 12:00 UTC)."""
        now = now_ms()
        moment = datetime.fromtimestamp(now / 1000, timezone.utc)
        key = week_key(now)
        due = moment.weekday() == self.cfg.report_weekday and moment.hour >= self.cfg.report_hour_utc
        if not force and (not due or key in self.state.data["reports"]):
            return
        text = weekly_report(list(self.state.trades.values()), now, "ROBÔ ÁSIA", self.cfg.risk_usdt,
                             "às 05:00 (fim da sessão)")
        climax = climax_lines([t for t in self.state.trades.values() if t["created_ms"] >= now - 7 * 86_400_000])
        self.notifier.send(text + ("\n\n" + climax if climax else ""))
        if not force:
            self.state.data["reports"].append(key)
            self.state.save()

    def run_forever(self):
        c = self.cfg
        start, end = next_session(now_ms(), c)
        clock = self.notifier.clock
        self.notifier.send(
            "🌏 <b>ROBÔ ÁSIA online</b>\n"
            f"Próximo plano: {clock.fmt(plan_time(start, c))}\n"
            f"Sessão asiática: {clock.fmt(start)} → {clock.fmt(end)}\n"
            f"Universo: OKX top {c.okx_top} • MEXC top {c.mexc_top} ({c.mexc_ranking})"
        )
        if c.plan_now_on_start:
            self.notifier.send("🧪 Plano de TESTE (ordens não registradas):")
            self.make_plan(*next_session(now_ms(), c), register=False)
        last_slot = None
        while True:
            now = now_ms()
            slot = now - now % INTERVAL_MS
            if slot != last_slot and now >= slot + c.close_delay_sec * 1000:
                last_slot = slot
                self.cycle()
            time.sleep(5)


def main(argv):
    cfg = load_config()
    bot = Bot(cfg)
    if "--test-telegram" in argv:
        ok = bot.notifier.send("✅ Robô Ásia: teste de conexão com o Telegram.")
        print("Mensagem enviada" if ok else "Falha no envio")
        return
    if "--report" in argv:
        bot.weekly_report(force=True)
        return
    if "--plan-now" in argv:
        bot.make_plan(*next_session(now_ms(), cfg), register=False)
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
