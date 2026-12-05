"""Robô ST Large Spread (ex-ST200) — o setup do Sniper no 2h, buscando movimentos longos até a SuperTrend do diário.

24h, a cada vela de 2h fechada, varre os futuros USDT-M da OKX e da MEXC e procura o setup do Bruno no 2h:
rompimento da SMA 21 com volume, confirmação e pullback na zona de ouro (0,5–0,618) com volume secando. A
ordem é limitada na zona, com o stop além do fundo/topo do rompimento (risco de 5 USDT). O alvo é a linha da
Dois tipos de operação, conforme a SuperTrend do diário:
  • CONTRA o D (volta à linha): alvo na linha da Pivot SuperTrend (1-2-10) do diário, só com espaço grande
    até ela (o "spread"): pelo menos 4R e 8% de distância.
  • A FAVOR do D: sem alvo fixo, o preço anda enquanto o volume sustentar (o próximo topo/fundo do D aparece
    só como referência).
Nos dois, o volume decide: em cada tempo (30m, 2h, 4h e D) compara o volume das últimas 10 velas a favor da
operação com o das velas contra; só alerta com volume a favor em pelo menos 3 dos 4 tempos, incluindo o D.

Gestão: em 1,5R o stop vai para a entrada e depois acompanha a SuperTrend do 2h. O robô avisa para sair quando
o volume virar contra no 30m e no 2h ao mesmo tempo (depois de 1,5R ou de passar do topo do impulso) ou se o
2h romper a SMA 21 contra, com volume. Nas operações contra o D, a saída é no alvo.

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
# Configuração do ST Large Spread (setup do Bruno no 2h, alvo na SuperTrend do diário).
#
# Os valores vêm das constantes abaixo, de variáveis de ambiente ou de um arquivo
# `.env.st200` na mesma pasta (que têm prioridade).
BASE_DIR = Path(__file__).resolve().parent

# >>> MAIS FÁCIL: deixe este arquivo como está e ponha os dados em "credenciais_st200.txt", na mesma pasta
#     ou numa pasta "credenciais" ao lado dele
#     (TELEGRAM_TOKEN=..., TELEGRAM_CHAT_ID=..., EMAIL_TO=..., EMAIL_APP_PASSWORD=..., um por linha).
#     Ele vale por cima dos campos abaixo; para atualizar o robô, é só trocar este arquivo. <<<
# >>> PREENCHA AQUI os dados do bot do Telegram do ST200 (o antigo bot do Profile) <<<
# (se existir um arquivo .env.st200 com esses nomes, ele tem prioridade)
TELEGRAM_TOKEN = "COLE_AQUI_O_TOKEN_DO_BOTFATHER"
TELEGRAM_CHAT_ID = "COLE_AQUI_O_CHAT_ID"

# >>> CÓPIA DOS ALERTAS NO GMAIL (para o Claude Duet acompanhar) <<<
# Cada mensagem do Telegram também vai por e-mail, com o assunto começando por "[Robôs]".
# Deixe "COLE_AQUI..." para não mandar e-mail. A senha é a "senha de app" do Google (16 letras),
# não a senha normal do Gmail.
EMAIL_TO = "COLE_AQUI_O_SEU_GMAIL"
EMAIL_APP_PASSWORD = "COLE_AQUI_A_SENHA_DE_APP"
EMAIL_ROBOT = "ST Large Spread"

# True = ao ligar, faz uma varredura de TESTE na hora (não registra os sinais). Depois volte para False.
SCAN_NOW_ON_START = False

# Ações, commodities e pré-IPO já ficam de fora. Para bloquear mais algum símbolo:
# EXTRA_BLOCKLIST = ["XYZ", "ABC"]
EXTRA_BLOCKLIST = []

# Teto da alavancagem sugerida. A sugestão já respeita a regra "liquidação a pelo menos o dobro da distância do
# stop"; confira também o máximo que a corretora permite para o par.
MAX_LEVERAGE = 125

# Quanto você aceita perder (em USDT) se o stop for atingido. O robô calcula o tamanho da posição,
# a margem e o lucro no alvo a partir deste valor.
RISK_USDT = 5.0

# O "spread": o alvo (linha da SuperTrend do diário) precisa pagar pelo menos este múltiplo do risco...
MIN_RR = 4.0
# ...e ficar a pelo menos esta distância (%) da entrada.
MIN_ROOM_PCT = 8.0

# Moedas: volume mínimo em 24h e variação máxima em 24h (acima disso, risco de manipulação).
MIN_VOLUME_USDT = 10_000_000
MAX_CHANGE_24H = 30.0

# Máximo de posições/ordens abertas no mesmo lado (LONG ou SHORT) ao mesmo tempo.
MAX_SAME_DIRECTION = 4

# Moedas com diagnóstico no console: a cada vela de 2h o robô escreve por que não houve alerta.
WATCH = ["BTC", "ETH"]

# Horas que a ordem limitada fica valendo (12 velas de 2h); também é cancelada se o preço passar do topo do impulso.
ENTRY_VALID_HOURS = 24

# Gestão: em quantos R o stop vai para a entrada (depois ele acompanha a SuperTrend do 2h).
BREAKEVEN_R = 1.5

# Volume: em quantos dos 4 tempos (30m, 2h, 4h, D) o volume precisa estar a favor (o D é obrigatório).
MIN_VOLUME_FRAMES = 3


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


@dataclass
class Config:
    # Alertas
    telegram_token: str = ""
    telegram_chat_id: str = ""
    display_tz: str = "America/Sao_Paulo"

    # Universo (só cripto)
    mexc_top: int = 200
    mexc_ranking: str = "volume"  # volume | gainers | movers
    okx_top: int = 300
    min_volume_usdt: float = 10_000_000
    max_change_24h: float = 30.0
    min_days_listed: int = 30
    exchange_priority: list = field(default_factory=lambda: ["OKX", "MEXC"])
    universe_refresh_min: int = 60
    extra_block: set = field(default_factory=set)

    # Setup (SMA 21 "amarela", volume na média de 20 "linha azul")
    vol_mult: float = 1.0          # volume do rompimento e da confirmação >= vol_mult x média
    trigger_window: int = 30       # o rompimento do 2h nas últimas 30 velas (60h)
    htf_window: int = 60           # setup dos tempos maiores nas últimas 60 velas
    min_retrace: float = 0.236     # pullback já começou (o topo está definido)
    dry_max: float = 0.7           # volume do pullback <= 70% do volume do impulso
    dry_strong: float = 0.5        # secando forte (<= 50%): ordem no 0,5; senão no 0,618
    pull_peak_max: float = 0.5     # maior vela do pullback < 50% da maior vela do impulso
    breakout_grace: int = 3        # 04/12: volume do rompimento pode chegar até 3 velas depois do cruzamento
    pullback_volume: bool = True   # 04/12: média do recuo pode passar de 70% da do impulso (travas por vela continuam)
    stop_buffer_atr: float = 0.2   # folga do stop além do 0,786
    min_stop_pct: float = 0.5
    max_stop_pct: float = 8.0
    min_rr: float = 4.0
    min_room_pct: float = 8.0      # distância mínima até o alvo (o "spread")
    breakeven_r: float = 1.5       # stop na entrada a partir daqui; depois segue a SuperTrend do 2h
    min_volume_frames: int = 3     # tempos (de 30m, 2h, 4h, D) com volume a favor; o D é obrigatório
    volume_window: int = 10        # velas comparadas em cada tempo
    min_score: int = 0             # a nota só informa; o filtro é o espaço até o alvo

    # Controle
    entry_valid_hours: int = 24
    fill_tolerance_pct: float = 0.15   # conta como executada se o preço chegar a até 0,15% da entrada
    max_alerts_per_scan: int = 3
    max_alerts_per_day: int = 20
    track_hours: int = 336         # 14 dias: o alvo do diário demora
    max_leverage: int = 125
    risk_usdt: float = 5.0
    max_same_direction: int = 4
    watch: set = field(default_factory=lambda: {"BTC", "ETH"})
    block_size: int = 70           # fórmula 70/70: blocos de 70 operações no relatório
    report_weekday: int = 6        # 6 = domingo
    report_hour_utc: int = 12      # 12 UTC = 09h em Brasília
    scan_now_on_start: bool = False
    close_delay_sec: int = 20
    state_file: Path = BASE_DIR / "state_cacador.json"


def load_config():
    # token, chat_id, Gmail e senha de app (preenchido uma vez no servidor): na pasta do robô ou em credenciais/
    load_env_file(BASE_DIR / "credenciais_st200.txt")
    load_env_file(BASE_DIR / "credenciais" / "credenciais_st200.txt")
    load_env_file(BASE_DIR / ".env.st200")
    priority = [x.strip().upper() for x in _str("EXCHANGE_PRIORITY", "OKX,MEXC").split(",") if x.strip()]
    return Config(
        telegram_token=_str("TELEGRAM_TOKEN") or _filled(TELEGRAM_TOKEN),
        telegram_chat_id=_str("TELEGRAM_CHAT_ID") or _filled(TELEGRAM_CHAT_ID),
        display_tz=_str("DISPLAY_TZ", "America/Sao_Paulo"),
        mexc_top=_int("MEXC_TOP", 200),
        mexc_ranking=_str("MEXC_RANKING", "volume").lower(),
        okx_top=_int("OKX_TOP", 300),
        min_volume_usdt=_float("MIN_VOLUME_USDT", MIN_VOLUME_USDT),
        max_change_24h=_float("MAX_CHANGE_24H", MAX_CHANGE_24H),
        min_days_listed=_int("MIN_DAYS_LISTED", 30),
        exchange_priority=priority or ["OKX", "MEXC"],
        universe_refresh_min=_int("UNIVERSE_REFRESH_MIN", 60),
        extra_block={x.strip().upper() for x in EXTRA_BLOCKLIST + _str("EXTRA_BLOCKLIST").split(",") if x.strip()},
        vol_mult=_float("VOL_MULT", 1.0),
        trigger_window=_int("TRIGGER_WINDOW", 30),
        htf_window=_int("HTF_WINDOW", 60),
        min_retrace=_float("MIN_RETRACE", 0.236),
        dry_max=_float("DRY_MAX", 0.7),
        dry_strong=_float("DRY_STRONG", 0.5),
        pull_peak_max=_float("PULL_PEAK_MAX", 0.5),
        breakout_grace=max(0, _int("BREAKOUT_GRACE", 3)),
        pullback_volume=_bool("PULLBACK_VOLUME", True),
        stop_buffer_atr=_float("STOP_BUFFER_ATR", 0.2),
        min_stop_pct=_float("MIN_STOP_PCT", 0.5),
        max_stop_pct=_float("MAX_STOP_PCT", 8.0),
        min_rr=_float("MIN_RR", MIN_RR),
        min_room_pct=_float("MIN_ROOM_PCT", MIN_ROOM_PCT),
        breakeven_r=_float("BREAKEVEN_R", BREAKEVEN_R),
        min_volume_frames=max(1, min(4, _int("MIN_VOLUME_FRAMES", MIN_VOLUME_FRAMES))),
        volume_window=max(3, _int("VOLUME_WINDOW", 10)),
        min_score=_int("MIN_SCORE", 0),
        entry_valid_hours=max(1, _int("ENTRY_VALID_HOURS", ENTRY_VALID_HOURS)),
        fill_tolerance_pct=max(0.0, _float("FILL_TOLERANCE_PCT", 0.15)),
        max_alerts_per_scan=_int("MAX_ALERTS_PER_SCAN", 3),
        max_alerts_per_day=_int("MAX_ALERTS_PER_DAY", 20),
        track_hours=_int("TRACK_HOURS", 336),
        max_leverage=max(1, _int("MAX_LEVERAGE", MAX_LEVERAGE)),
        risk_usdt=max(0.0, _float("RISK_USDT", RISK_USDT)),
        max_same_direction=max(1, _int("MAX_SAME_DIRECTION", MAX_SAME_DIRECTION)),
        watch={x.strip().upper() for x in WATCH + _str("WATCH").split(",") if x.strip()},
        block_size=max(1, _int("BLOCK_SIZE", 70)),
        report_weekday=_int("REPORT_WEEKDAY", 6) % 7,
        report_hour_utc=_int("REPORT_HOUR_UTC", 12) % 24,
        scan_now_on_start=_bool("SCAN_NOW_ON_START", SCAN_NOW_ON_START),
        close_delay_sec=_int("CLOSE_DELAY_SEC", 20),
        state_file=Path(_str("STATE_FILE") or BASE_DIR / "state_cacador.json"),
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
             "2h": 2 * HOUR_MS, "4h": 4 * HOUR_MS, "1d": 24 * HOUR_MS}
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
        bar = {"5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "2h": "2H", "4h": "4H", "1d": "1Dutc"}[interval]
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
        if interval == "2h":  # a MEXC não tem velas de 2h: monta a partir das de 1h
            return aggregate(self.candles(symbol, 2 * limit + 2, "1h"), INTERVALS["2h"])[-limit:]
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
# Estratégia do ST Large Spread: o setup do Sniper (Bruno Aguiar) no 2h, com alvo na SuperTrend do diário.
#
# O setup é um só e aparece em todos os tempos gráficos (horários em UTC):
#
#   1. Rompimento: a vela fecha além da SMA 21 ("amarela") com volume na média de 20 ("linha azul")
#      ou acima.
#   2. Confirmação: a vela seguinte fecha do mesmo lado da SMA 21, também com volume na linha azul.
#   3. Fibonacci do fundo do rompimento ao topo do impulso; o pullback volta à zona de ouro
#      (0,5–0,618) com volume secando.
#
# Gatilho e entrada no 2h, nos dois sentidos (as funções abaixo valem para qualquer tempo gráfico; os
# nomes c30 vêm do Sniper e aqui recebem velas de 2h). O 4h e o diário dão o contexto. Em cada tempo maior o robô identifica o setup ativo (o último rompimento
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


def pivot_supertrend_lines(candles, pp=1, factor=2.0, period=10):
    """Pivot Point SuperTrend (1-2-10) com as linhas: (tendência, linha de compra, linha de venda).

    A linha que aparece no gráfico é a de compra (abaixo do preço) quando a tendência é +1 e a de venda
    (acima) quando é -1.
    """
    n = len(candles)
    if n < period + 2 * pp + 3:
        return [0] * n, [None] * n, [None] * n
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
    return trend, tup, tdn


def pivot_supertrend(candles, pp=1, factor=2.0, period=10):
    """Pivot Point SuperTrend (1-2-10), mesma lógica do indicador do TradingView: +1 alta, -1 baixa."""
    return pivot_supertrend_lines(candles, pp, factor, period)[0]


def st_line(candles):
    """(tendência, valor da linha visível) da última vela; (0, None) sem dados."""
    trend, up, dn = pivot_supertrend_lines(candles)
    if not candles or not trend[-1]:
        return 0, None
    return trend[-1], (up[-1] if trend[-1] > 0 else dn[-1])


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
        return f"sem cruzamento da SMA 21 nas últimas {cfg.trigger_window} velas de 2h"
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
    """Gatilho no 2h: setup ativo confirmado, pullback começando com volume secando e a zona ainda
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


VOLUME_TFS = ("30m", "2h", "4h", "1d")


def volume_favors(candles, direction, n=10):
    """Nas últimas n velas, as velas a favor da operação têm mais volume que as contra? None sem dados."""
    rows = candles[-n:] if candles else []
    if len(rows) < n:
        return None
    up = sum(c[V] for c in rows if c[C] > c[O])
    down = sum(c[V] for c in rows if c[C] < c[O])
    return up > down if direction == "LONG" else down > up


def volume_panel(frames, direction, n=10):
    """{tempo: True/False/None} do volume a favor em 30m, 2h, 4h e D."""
    return {tf: volume_favors(frames.get(tf), direction, n) for tf in VOLUME_TFS}


def volume_text(panel):
    names = {"1d": "D"}
    return " • ".join(f"{names.get(tf, tf)} {'✅' if v else '⚠️' if v is False else '–'}" for tf, v in panel.items())


def contra_target(d1, direction, entry, impulse_end):
    """Operação contra o D: alvo na linha da SuperTrend do diário, à frente da entrada e além do impulso do 2h.

    Devolve (preço, None) ou (None, motivo).
    """
    _, line = st_line(d1)
    sign = 1 if direction == "LONG" else -1
    if line is None:
        return None, "sem SuperTrend do diário"
    if sign * (line - entry) <= 0 or sign * (line - impulse_end) <= 0:
        return None, "o preço já chegou na linha da SuperTrend do D (sem espaço)"
    return line, None


def favor_reference(d1, direction, entry, impulse_end):
    """Operação a favor do D: o próximo topo do diário além da entrada e do impulso (na venda, o fundo).

    Só referência (a operação não tem alvo fixo). Devolve o preço ou None (máxima/mínima superada).
    """
    short = direction == "SHORT"
    space = mirror(d1) if short else d1
    e, top = (-entry, -impulse_end) if short else (entry, impulse_end)
    above = sorted(x for x in swing_highs(space) if x > e and x > top)
    if not above:
        return None
    return -above[0] if short else above[0]


def build_signal(c2h, htf, cfg, why=None):
    """Monta o sinal a partir do gatilho do 2h.

    htf: {"30m": velas, "4h": velas, "1d": velas} (o diário é obrigatório). Contra a SuperTrend do D: alvo na
    linha do D, com filtro de espaço. A favor: sem alvo fixo. Nos dois, volume a favor em 3 dos 4 tempos (com o D).
    """
    note = why.append if why is not None else (lambda _: None)
    trig = trigger(c2h, cfg, why)
    if trig is None:
        return None
    d1 = htf.get("1d") or []
    if len(d1) < 30:
        note("poucas velas do diário")
        return None
    s, entry, stop, fib = trig
    direction = s.direction
    sign = 1 if direction == "LONG" else -1
    risk = abs(entry - stop)
    trend, _ = st_line(d1)
    if not trend:
        note(f"{direction}: sem SuperTrend do diário")
        return None
    mode = "FAVOR" if trend == sign else "CONTRA"

    panel = volume_panel({"30m": htf.get("30m"), "2h": c2h, "4h": htf.get("4h"), "1d": d1}, direction,
                         cfg.volume_window)
    if sum(v is True for v in panel.values()) < cfg.min_volume_frames or panel["1d"] is not True:
        note(f"{direction}: volume a favor só em {sum(v is True for v in panel.values())}/4 tempos "
             f"({volume_text(panel)}; precisa {cfg.min_volume_frames} com o D)")
        return None

    if mode == "CONTRA":
        target, reason = contra_target(d1, direction, entry, s.end)
        if target is None:
            note(f"{direction}: {reason}")
            return None
        rr = abs(target - entry) / risk
        room = abs(target - entry) / abs(entry) * 100
        if rr < cfg.min_rr or room < cfg.min_room_pct:
            note(f"{direction}: espaço até a SuperTrend do D de {room:.1f}% e {rr:.1f}R "
                 f"(precisa {cfg.min_room_pct:g}% e {cfg.min_rr:g}R)")
            return None
        tps, label, reference = [target], "linha da SuperTrend do diário", None
    else:
        tps, label, rr, room = [], "sem alvo fixo (segue o volume)", 0.0, None
        reference = favor_reference(d1, direction, entry, s.end)

    frames = {tf: active_setup(htf[tf], cfg.htf_window, cfg.vol_mult, cfg.breakout_grace) if htf.get(tf) else None
              for tf in ("4h", "1d")}
    f4 = frames["4h"]
    if f4 is not None and f4.direction == direction and f4.phase == "INVALIDADO":
        note(f"{direction}: o 4h deste lado está invalidado")
        return None
    score = 50
    if f4 is not None:
        if f4.direction == direction:
            score += 15 + (10 if f4.phase in ("ZONA", "PROFUNDO") else 0)
        else:
            score += 5 if f4.phase == "PULLBACK" else (-15 if f4.phase == "IMPULSO" else -5)
    if s.vol_ratio <= cfg.dry_strong:
        score += 5
    if s.vol_break >= 1.5:
        score += 5
    if rr >= 6 or all(v is True for v in panel.values()):
        score += 10
    st = {tf: pivot_supertrend(cs)[-1] if cs else 0
          for tf, cs in (("30m", htf.get("30m")), ("2h", c2h), ("4h", htf.get("4h")), ("1d", d1))}
    signal = Signal(direction, entry, stop, tps, c2h[-1][C], c2h[-1][T], setup="LARGE_SPREAD", score=score)
    signal.details = {"fib": fib, "start": s.start, "end": s.end, "vol_break": s.vol_break,
                      "vol_ratio": s.vol_ratio, "breakout_ms": s.breakout_ms, "novo": s.novo, "mode": mode,
                      "target_label": label, "room_pct": room, "reference": reference, "volume": panel,
                      "frames": {tf: (f.direction, f.phase) if f else None for tf, f in frames.items()},
                      "st": st, "notes": []}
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
    """A última vela (2h) rompeu a SMA 21 contra a operação, com volume na linha azul?"""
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
# TRACKER
# ======================================================================
# Persistência do estado e acompanhamento das ordens planejadas (execução, TPs, stop).
log = logging.getLogger("robo_st200.tracker")
T, O, H, L, C, V = range(6)
KEEP_CLOSED_MS = 30 * 86_400_000  # operações duram até 14 dias; o relatório olha os sinais da semana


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
            if stop == trade["entry"]:
                result = "BREAKEVEN"
            elif stop > trade["entry"] if long else stop < trade["entry"]:
                result = "STOP_MOVEL"  # stop já no lucro (SuperTrend do 2h)
            else:
                result = "STOP"
            _close(trade, result, stop)
            events.append((result, stop, close_ts))
            break
        best = trade.get("best", trade["entry"])
        trade["best"] = max(best, c[H]) if long else min(best, c[L])
        while trade["tp_hits"] < len(trade["tps"]):
            tp = trade["tps"][trade["tp_hits"]]
            if not (c[H] >= tp if long else c[L] <= tp):
                break
            trade["tp_hits"] += 1
            events.append(("TP", tp, close_ts))
            if trade["tp_hits"] == 1 and move_stop_to_entry:
                trade["current_stop"] = trade["entry"]
        if trade["tps"] and trade["tp_hits"] == len(trade["tps"]):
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


def exit_on_contrary(trade, c30, interval_ms=2 * HOUR_MS):
    """Saída no rompimento contrário (regra 4 do Bruno), depois que o preço passou do topo do impulso.

    c30: velas fechadas do tempo do gatilho (2h). Devolve [("SAIDA", preço, ts)] ou [].
    """
    if trade["status"] != "ATIVO" or not trade.get("armed_ms") or len(c30) < 22:
        return []
    last = c30[-1]
    close_ts = last[T] + interval_ms
    if close_ts <= max(trade["armed_ms"], trade.get("exit_checked_ms", 0)):
        return []
    trade["exit_checked_ms"] = close_ts
    if not contrary_break(c30, trade["direction"]):
        return []
    _close(trade, "SAIDA", last[C])
    return [("SAIDA", last[C], close_ts)]


def trail_stop(trade, c2h, breakeven_r):
    """Stop na entrada quando o preço anda breakeven_r a favor; depois, na linha da SuperTrend do 2h.

    Devolve [("STOP_ENTRADA" | "STOP_SUBIU", novo stop, ts)] ou [].
    """
    if trade["status"] != "ATIVO" or trade.get("filled_ms") is None:
        return []
    long = trade["direction"] == "LONG"
    sign = 1 if long else -1
    entry, risk = trade["entry"], abs(trade["entry"] - trade["stop"])
    best = trade.get("best", entry)
    if not risk:
        return []
    ts = c2h[-1][T] + 2 * HOUR_MS if c2h else int(time.time() * 1000)
    if not trade.get("breakeven_ms"):
        if sign * (best - entry) / risk < breakeven_r:
            return []
        trade["breakeven_ms"] = ts
        if sign * (trade["current_stop"] - entry) < 0:
            trade["current_stop"] = entry
            return [("STOP_ENTRADA", entry, ts)]
        return []
    if len(c2h) < 30 or ts <= trade.get("trail_checked_ms", 0):
        return []
    trade["trail_checked_ms"] = ts
    trend, line = st_line(c2h)
    if line is None or trend != sign or sign * (c2h[-1][C] - line) <= 0:
        return []
    # Só avisa quando o ganho garantido melhora pelo menos 0,5R (evita mensagem a cada vela).
    if sign * (line - trade["current_stop"]) / risk < 0.5:
        return []
    trade["current_stop"] = line
    return [("STOP_SUBIU", line, ts)]


def exit_on_volume(trade, c30, c2h, n=10):
    """Saída quando o volume vira contra no 30m e no 2h ao mesmo tempo.

    Só vale depois de 1,5R (stop na entrada) ou de o preço passar do topo do impulso: antes disso quem protege
    é o stop. Confere uma vez por vela de 30m. Devolve [("SAIDA_VOLUME", preço, ts)] ou [].
    """
    if trade["status"] != "ATIVO" or not (trade.get("breakeven_ms") or trade.get("armed_ms")) or not c30:
        return []
    ts = c30[-1][T] + 30 * 60_000
    if ts <= trade.get("volume_checked_ms", 0):
        return []
    trade["volume_checked_ms"] = ts
    if volume_favors(c30, trade["direction"], n) is False and volume_favors(c2h, trade["direction"], n) is False:
        _close(trade, "SAIDA", c30[-1][C])
        return [("SAIDA_VOLUME", c30[-1][C], ts)]
    return []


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
    return entry, risk, sign, rr, 1 / len(rr) if rr else 1.0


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
    lines += mfe_lines(closed)
    lines += favor_lines(closed)
    lines += novo_lines(closed)
    lines += ["", "<i>Gestão simulada: stop na entrada em 1,5R e depois na SuperTrend do 2h; contra o D, saída no "
                  "alvo; a favor, saída no aviso de volume ou no stop móvel; sem taxas.</i>"]
    return "\n".join(lines)


def novo_lines(closed):
    """Regras de volume de 04/12 contra o setup clássico: as novas estão ajudando?"""
    groups = {"🆕 Regras novas de volume": [], "Setup clássico": []}
    for t, r in closed:
        if "novo" in t:  # só as operações registradas depois de 04/12
            groups["🆕 Regras novas de volume" if t["novo"] else "Setup clássico"].append(r)
    if not any(groups.values()):
        return []
    return ["", "<b>Volume: regras de 04/12</b>"] + [_line(k, v) for k, v in groups.items() if v]


def favor_lines(closed):
    """Operações a favor do D (sem alvo): quanto andaram e quanto a saída capturou."""
    rows = []
    for t, r in closed:
        risk = abs(t["entry"] - t["stop"])
        if not risk or "best" not in t or t.get("tps"):
            continue
        sign = 1 if t["direction"] == "LONG" else -1
        rows.append((sign * (t["best"] - t["entry"]) / risk, r))
    if not rows:
        return []
    mfe = sum(x[0] for x in rows) / len(rows)
    got = sum(x[1] for x in rows) / len(rows)
    return [f"🌊 <b>A favor do D</b>: andou em média {mfe:.1f}R a favor • a saída capturou {got:+.1f}R por operação"]


def mfe_lines(closed):
    """Até onde o preço foi a favor (em R) comparado com o alvo: o alvo do diário está curto ou longe?

    Só as operações contra o D (as a favor não têm alvo fixo).
    """
    rows = []
    for t, r in closed:
        risk = abs(t["entry"] - t["stop"])
        if not risk or "best" not in t or not t.get("tps"):
            continue
        sign = 1 if t["direction"] == "LONG" else -1
        rows.append((sign * (t["best"] - t["entry"]) / risk, sign * (t["tps"][0] - t["entry"]) / risk, r))
    if not rows:
        return []
    mfe = sum(x[0] for x in rows) / len(rows)
    tgt = sum(x[1] for x in rows) / len(rows)
    reached = sum(x[0] >= x[1] for x in rows)
    return ["", f"🎯 <b>Alvo x movimento</b>: a favor em média {mfe:.1f}R • alvo médio {tgt:.1f}R • "
                f"chegaram ao alvo {reached}/{len(rows)}"]


def week_key(now_ms):
    year, week, _ = datetime.fromtimestamp(now_ms / 1000, timezone.utc).isocalendar()
    return f"{year}-W{week:02d}"

# ======================================================================
# ALERTS
# ======================================================================
# Mensagens do ST Large Spread no Telegram.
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
        favor = d.get("mode") == "FAVOR"
        tp = signal.tps[0] if signal.tps else None
        fib = f"{d['fib']:.3f}".rstrip("0").replace(".", ",")
        top = "topo" if long else "fundo"
        st = " ".join(f"{'D' if tf == '1d' else tf} {'↑' if v > 0 else '↓' if v < 0 else '–'}" for tf, v in d["st"].items())
        be = e + (1 if long else -1) * self.cfg.breakeven_r * signal.risk
        if favor:
            ref_px = d.get("reference")
            ref_txt = (f" • referência: {top} do D em <code>{price(ref_px, e)}</code> ({pct(ref_px, e):+.2f}% • "
                       f"{abs(ref_px - e) / signal.risk:.1f}R)" if ref_px else f" • {top} do D já superado (sem referência)")
            mode_line = "🌊 <b>A favor do diário</b>: sem alvo fixo, segue o volume"
            target_line = f"✅ <b>Alvo:</b> sem alvo fixo — segue o volume{ref_txt}"
        else:
            gain = f" • +{usdt(risk * signal.rr(tp))} USDT" if risk else ""
            mode_line = (f"↩️ <b>Contra o diário</b> (volta à linha): espaço até a SuperTrend do D "
                         f"<b>{d['room_pct']:.1f}%</b> ({signal.rr(tp):.1f}R)").replace(".", ",")
            target_line = (f"✅ <b>Alvo:</b> <code>{price(tp, e)}</code> ({pct(tp, e):+.2f}% • {signal.rr(tp):.1f}R{gain}) — "
                           f"{d['target_label']}")
        lines = [
            f"🏹 <b>ST LARGE SPREAD</b> — {side}",
            f"<b>#{html.escape(market.pair)}</b> 2h • {market.exchange} Futuros",
            mode_line,
            f"📊 <b>Volume a favor</b> (últimas {self.cfg.volume_window} velas): {volume_text(d['volume'])}",
            self.setup_line(d),
            f"⏰ {self.clock.fmt(signal.candle_time_ms + 2 * HOUR_MS)}",
            "",
            f"📌 <b>Ordem: {signal.order_type}</b> em <code>{price(e, ref)}</code> (Fibo {fib} do 2h)",
            f"🛑 <b>Stop:</b> <code>{price(signal.stop, ref)}</code> ({pct(signal.stop, e):+.2f}%, {'abaixo do fundo' if long else 'acima do topo'} do rompimento"
            + (f" • −{usdt(risk)} USDT)" if risk else ")"),
            target_line,
            *mexc_line(e, signal.stop, signal.tps),
            f"⚙️ <b>Alavancagem máx.:</b> {lev}x (isolada; acima disso a liquidação chega antes do stop; "
            "se a corretora permitir menos para o par, use o máximo dela)",
            *self.position_lines(market, signal, lev),
            "",
            f"📍 Preço agora: <code>{price(signal.last_price, ref)}</code> (entrada a {pct(e, signal.last_price):+.2f}%)",
            f"📐 Fibo do 2h: {price(d['start'], ref)} → {top} {price(d['end'], ref)}",
            "🧭 " + " • ".join(self.frame_line(tf, d["frames"].get(tf), signal.direction)
                              for tf in ("4h", "1d")).replace("1d:", "D:"),
            f"📈 SuperTrend 1-2-10: {st}",
            f"🔎 Nota {signal.score}/100 • 💧 Volume 24h: {market.quote_volume / 1e6:,.0f}M USDT",
            "",
            f"⌛ Cancelar se não executar até {self.clock.fmt(valid_until_ms)} ou se o preço passar do {top} "
            f"<code>{price(d['end'], ref)}</code> antes.",
            f"🛡 Gestão: {'sem alvo' if favor else 'saída no alvo'}. Em <code>{price(be, ref)}</code> "
            f"({self.cfg.breakeven_r:g}R) o stop vai para a entrada; depois acompanha a SuperTrend do 2h (o robô avisa "
            "cada ajuste). O robô avisa para sair se o volume virar contra no 30m e no 2h ou se o 2h romper a SMA 21 "
            "contra, com volume.",
            "<i>Alerta informativo, não é recomendação de investimento.</i>",
        ]
        return "\n".join(lines)

    @staticmethod
    def setup_line(d):
        """Linha do setup; diz quando o sinal só passou pelas regras de volume de 04/12."""
        novo = d.get("novo") or []
        if "rompimento com volume atrasado" in novo:
            rompeu = "rompeu a SMA 21, o volume veio nas velas seguintes"
        else:
            rompeu = f"rompeu a SMA 21 com volume {d['vol_break']:.1f}× a média"
        recuo = "com volume" if "pullback com volume" in novo else "com volume secando"
        txt = f"Setup no 2h: {rompeu} e confirmou; pullback {recuo} ({d['vol_ratio']:.2f}× o do impulso)".replace(".", ",")
        if novo:
            txt += "\n🆕 <b>Regra nova (04/12):</b> " + " e ".join(novo)
        return txt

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
            text = (f"🔁 <b>Rompimento contrário no 2h: saia a mercado</b> (~<code>{price(level, ref)}</code>, "
                    f"{pct(level, e):+.2f}%)")
        elif event == "SAIDA_VOLUME":
            text = (f"📉 <b>Volume virou contra no 30m e no 2h: saia a mercado</b> (~<code>{price(level, ref)}</code>, "
                    f"{pct(level, e):+.2f}%)")
        elif event == "STOP_ENTRADA":
            text = (f"🛡 Andou {self.cfg.breakeven_r:g}R a favor: <b>suba o stop para a entrada</b> "
                    f"<code>{price(level, ref)}</code>. A operação não perde mais.")
        elif event == "STOP_SUBIU":
            risk = abs(e - trade["stop"])
            locked = (level - e) / risk * (1 if trade["direction"] == "LONG" else -1) if risk else 0.0
            text = (f"🔒 <b>Suba o stop para</b> <code>{price(level, ref)}</code> (SuperTrend do 2h) • "
                    f"garante {locked:+.1f}R" + (f" ({locked * (trade.get('risk_usdt') or 0):+.2f} USDT)"
                                                 if trade.get("risk_usdt") else ""))
        else:
            label = {"TP": "✅ Alvo atingido", "STOP": "🛑 Stop atingido",
                     "BREAKEVEN": "⚖️ Saída no zero a zero", "STOP_MOVEL": "🔒 Stop móvel atingido (no lucro)",
                     "TEMPO": "⏱ Encerrado por tempo (feche a posição)"}[event]
            text = f"{label} em <code>{price(level, ref)}</code> ({pct(level, e):+.2f}%)"
        return (f"<b>ST LARGE SPREAD</b> • #{html.escape(trade['pair'])} {trade['direction']} ({trade['exchange']})\n"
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
        stats = {"tp": 0, "stop": 0, "trail": 0, "exit": 0, "expired": 0, "running": 0, "other": 0}
        for t in trades:
            if t["status"] != "ENCERRADO":
                stats["running"] += 1
            elif t["tp_hits"] > 0:
                stats["tp"] += 1
            elif t["result"] == "STOP":
                stats["stop"] += 1
            elif t["result"] in ("STOP_MOVEL", "BREAKEVEN"):
                stats["trail"] += 1
            elif t["result"] == "SAIDA":
                stats["exit"] += 1
            elif t["result"] == "EXPIRADO":
                stats["expired"] += 1
            else:
                stats["other"] += 1
        names = {"TP1": "ALVO", "SAIDA": "SAÍDA (aviso do robô)", "EXPIRADO": "NÃO EXECUTOU",
                 "STOP_MOVEL": "STOP MÓVEL (lucro)", "BREAKEVEN": "ZERO A ZERO"}
        lines = [f"🏹 <b>ST LARGE SPREAD</b> — resumo do dia {day}",
                 f"Sinais: {len(trades)} • Alvo: {stats['tp']} • Stop: {stats['stop']} • Stop móvel/zero: "
                 f"{stats['trail']} • Saída antecipada: "
                 f"{stats['exit']} • Não executadas: {stats['expired']} • Em andamento: {stats['running']}", ""]
        for t in trades:
            tag = names.get(t["result"], t["result"] or t["status"])
            lines.append(f"• {html.escape(t['pair'])} {t['order_type']} ({t['exchange']}) — {tag}")
        return "\n".join(lines)

# ======================================================================
# MAIN
# ======================================================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout, force=True)
log = logging.getLogger("robo_st200")

TF_MS = 2 * HOUR_MS  # tempo do gatilho
HTF_LIMITS = {"30m": 60, "4h": 150, "1d": 150}


def now_ms():
    return int(time.time() * 1000)


def day_key(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def setup_id(market, signal):
    return f"{market.exchange}:{market.symbol}:{signal.direction}:{signal.details['breakout_ms']}"


def block_stats(history, size):
    """Fórmula 70/70: [(número do bloco, operações, acertos, R)] do mais antigo ao atual."""
    out = []
    for n, i in enumerate(range(0, len(history), size), 1):
        rs = [h["r"] for h in history[i:i + size]]
        out.append((n, len(rs), sum(r > 0 for r in rs), sum(rs)))
    return out


class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.exchanges = build_exchanges(cfg)
        self.notifier = Notifier(cfg)
        self.state = State(cfg.state_file)
        self.state.data.setdefault("setups", [])
        self.state.data.setdefault("history", [])
        self.state.data.setdefault("shadows", [])
        self.universe = []
        self.universe_at = 0
        self.htf = {}  # (corretora, símbolo, tempo) -> (vela de referência, velas)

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
                markets = exchange.top_markets(limits[name], self.cfg.min_volume_usdt)
                # Fora as que andaram demais em 24h: pumps e dumps sujeitos a manipulação.
                per_exchange[name] = [m for m in markets if abs(m.change_pct) <= self.cfg.max_change_24h]
                log.info("%s: %d mercados no universo (%d fora por variação > %.0f%%)", name,
                         len(per_exchange[name]), len(markets) - len(per_exchange[name]), self.cfg.max_change_24h)
            except ExchangeError as exc:
                log.error("%s: falha ao montar universo: %s", name, exc)
        seen, universe = set(), []
        order = self.cfg.exchange_priority + [n for n in per_exchange if n not in self.cfg.exchange_priority]
        for name in order:
            for market in per_exchange.get(name, []):
                if market.base in seen or any(same_asset(market, u) for u in universe):
                    continue
                seen.add(market.base)
                universe.append(market)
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
                except Exception as exc:  # um ativo com erro não derruba a varredura
                    errors += 1
                    log.debug("%s %s: %s", futures[future].exchange, futures[future].symbol, exc)
        return results, errors

    # ------------------------------------------------------------ varredura
    def htf_candles(self, market, tf, now):
        """Velas fechadas do tempo maior, buscadas de novo só quando fecha uma vela nova."""
        size = INTERVALS[tf]
        slot = now - now % size
        key = (market.exchange, market.symbol, tf)
        cached = self.htf.get(key)
        if cached is None or cached[0] != slot:
            candles = self.exchanges[market.exchange].candles(market.symbol, HTF_LIMITS[tf], tf)
            self.htf[key] = (slot, closed_only(candles, now, size))
        return self.htf[key][1]

    def _blocked(self, market):
        """Já existe ordem ou posição aberta nessa moeda?"""
        return any(t["base"] == market.base and t["status"] != "ENCERRADO" for t in self.state.trades.values())

    def scan(self, register=True):
        self.refresh_universe(force=not register)
        if not self.universe:
            log.warning("Universo vazio; varredura cancelada")
            return
        now = now_ms()
        key = day_key(now)
        sent_today = len(self.state.session_trades(key))
        if register and sent_today >= self.cfg.max_alerts_per_day:
            log.info("Limite diário de sinais atingido (%d)", sent_today)
            return
        alerted = set(self.state.data["setups"])

        def evaluate(market):
            ex = self.exchanges[market.exchange]
            c30 = closed_only(ex.candles(market.symbol, 150, "2h"), now, TF_MS)
            if not c30 or now - (c30[-1][0] + TF_MS) >= TF_MS:
                return None  # sem a vela de 2h que acabou de fechar (dado defasado)
            watch = market.base in self.cfg.watch
            why = [] if watch else None

            def explain(reason):
                if watch:
                    log.info("Diagnóstico %s: %s", market.base, reason)

            if trigger(c30, self.cfg, why) is None:
                explain(why[-1] if why else "sem gatilho")
                return None
            htf = {tf: self.htf_candles(market, tf, now) for tf in ("30m", "4h", "1d")}
            if len(htf["1d"]) < self.cfg.min_days_listed:
                return None  # listada há pouco tempo
            why = [] if watch else None
            signal = build_signal(c30, htf, self.cfg, why)
            if signal is None:
                explain(why[-1] if why else "sem sinal")
                return None
            if register and setup_id(market, signal) in alerted:
                explain(f"{signal.direction}: setup já alertado antes")
                return None
            add_liquidity_score(signal, market.quote_volume)
            if signal.score < self.cfg.min_score:
                frames = " • ".join(f"{tf} {f[0]} {f[1]}" if f else f"{tf} sem setup"
                                    for tf, f in signal.details["frames"].items())
                explain(f"{signal.direction}: nota {signal.score} < {self.cfg.min_score} ({frames})")
            elif register and self._blocked(market):
                explain(f"{signal.direction}: já há ordem/posição aberta nesta moeda")
            return signal

        started = time.time()
        found, errors = self._map_markets(self.universe, evaluate)
        log.info("Varredura: %d moedas em %.0fs, %d candidatos, %d erros",
                 len(self.universe), time.time() - started, len(found), errors)
        created = now - now % INTERVAL_MS
        found = sorted(((m, s) for m, s in found if s.score >= self.cfg.min_score
                        and not (register and self._blocked(m))),
                       key=lambda item: item[1].score, reverse=True)
        room = self.cfg.max_alerts_per_day - sent_today if register else self.cfg.max_alerts_per_scan
        valid_until = created + self.cfg.entry_valid_hours * 3_600_000
        per_side = {}
        for t in self.state.open_trades():
            per_side[t["direction"]] = per_side.get(t["direction"], 0) + 1
        sent = 0
        for market, signal in found:
            if sent >= max(0, min(self.cfg.max_alerts_per_scan, room)):
                break
            if register and per_side.get(signal.direction, 0) >= self.cfg.max_same_direction:
                log.info("%s %s ignorado: já há %d ordens/posições %s abertas", market.exchange, market.pair,
                         self.cfg.max_same_direction, signal.direction)
                continue
            log.info("SINAL %s %s %s %.8g score=%d", market.exchange, market.pair, signal.order_type,
                     signal.entry, signal.score)
            if self.notifier.send(self.notifier.signal_message(market, signal, valid_until)):
                sent += 1
                per_side[signal.direction] = per_side.get(signal.direction, 0) + 1
                if register:
                    trade = new_trade(market, signal, key, created, created, valid_until, self.cfg.risk_usdt)
                    trade["cancel_level"] = trade["arm_level"] = signal.details["end"]
                    trade["fill_tolerance"] = self.cfg.fill_tolerance_pct / 100
                    trade["mode"] = signal.details["mode"]
                    trade["novo"] = signal.details.get("novo") or []
                    trade["order_type"] = (f"{signal.order_type} "
                                           f"({'a favor do D' if trade['mode'] == 'FAVOR' else 'contra o D'})")
                    self.state.add(trade)
                    self.state.data["setups"] = (self.state.data["setups"] + [setup_id(market, signal)])[-500:]
        self.state.save()

    # ------------------------------------------------------------ acompanhamento
    def _record(self, trade):
        """Guarda o resultado das operações executadas (para os blocos de 70 da fórmula 70/70)."""
        r = realized_r(trade)
        if r is not None:
            self.state.data["history"] = (self.state.data["history"]
                                          + [{"id": trade["id"], "ms": now_ms(), "r": round(r, 3)}])[-2000:]

    def track_shadows(self):
        """Acompanha o que teria acontecido depois de cada saída antecipada (para o relatório)."""
        pending = [sh for sh in self.state.data["shadows"] if not sh["result"]]
        if not pending:
            return
        now = now_ms()

        def fetch(ref):
            return closed_only(self.exchanges[ref.exchange].candles(ref.symbol, 100), now)

        refs = [SimpleNamespace(exchange=sh["exchange"], symbol=sh["symbol"], shadow=sh) for sh in pending]
        results, _ = self._map_markets(refs, fetch)
        for ref, candles in results:
            advance_shadow(ref.shadow, candles)

    def track(self):
        try:
            self.track_shadows()
        except Exception:
            log.exception("Erro no acompanhamento das saídas antecipadas")
        trades = self.state.open_trades()
        if not trades:
            self.state.save()
            return
        now = now_ms()

        def fetch(ref):
            return closed_only(self.exchanges[ref.exchange].candles(ref.symbol, 100), now)

        refs = [SimpleNamespace(exchange=t["exchange"], symbol=t["symbol"], trade=t) for t in trades]
        results, errors = self._map_markets(refs, fetch)
        for ref, candles in results:
            trade = ref.trade
            events = advance(trade, candles, self.cfg.track_hours, move_stop_to_entry=False)
            if trade["status"] == "ATIVO":
                try:
                    c2h = closed_only(self.exchanges[ref.exchange].candles(ref.symbol, 60, "2h"), now, TF_MS)
                    events += trail_stop(trade, c2h, self.cfg.breakeven_r)
                    if trade.get("armed_ms"):
                        events += exit_on_contrary(trade, c2h, TF_MS)
                    if trade["status"] == "ATIVO":
                        c30 = closed_only(self.exchanges[ref.exchange].candles(ref.symbol, 30, "30m"), now,
                                          INTERVALS["30m"])
                        events += exit_on_volume(trade, c30, c2h, self.cfg.volume_window)
                    for _, level, _ in climax_check(trade, c2h, TF_MS):
                        self.notifier.send(climax_message("🏹 <b>ST LARGE SPREAD</b>", trade, level, "2h"))
                except Exception as exc:
                    log.warning("%s %s: sem velas de 2h para a gestão (%s)", ref.exchange, ref.symbol, exc)
            for event, level, ts in events:
                self.notifier.send(self.notifier.event_message(trade, event, level, ts))
            if events and trade["status"] == "ENCERRADO":
                self._record(trade)
            for event, level, ts in events:
                if event in ("SAIDA", "SAIDA_VOLUME") and trade.get("tps"):
                    self.state.data["shadows"] = (self.state.data["shadows"]
                                                  + [new_shadow(trade, ts, self.cfg.track_hours)])[-300:]
        if errors:
            log.warning("Acompanhamento: %d ativos sem dados neste ciclo", errors)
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

        # A cada vela de 2h fechada.
        if now % TF_MS < INTERVAL_MS:
            try:
                self.scan()
            except Exception:
                log.exception("Erro na varredura")

        # Resumo do dia anterior (UTC = 21h às 21h em Brasília), uma vez, depois que ele fecha.
        if now % DAY_MS >= INTERVAL_MS:
            key = day_key(now - DAY_MS)
            if key not in self.state.data["summaries"]:
                trades = self.state.session_trades(key)
                if trades:
                    self.notifier.send(self.notifier.summary_message(key, trades, self.blocks()))
                self.state.data["summaries"].append(key)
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
        text = weekly_report(list(self.state.trades.values()), now, "ST LARGE SPREAD", self.cfg.risk_usdt)
        since = now - 7 * DAY_MS
        week_shadows = [sh for sh in self.state.data["shadows"] if sh["created_ms"] >= since]
        climax = climax_lines([t for t in self.state.trades.values() if t["created_ms"] >= since])
        self.notifier.send(text + "\n\n" + self.notifier.exit_lines(week_shadows) + ("\n\n" + climax if climax else ""))
        if not force:
            self.state.data["reports"].append(key)
            self.state.save()

    def run_forever(self):
        c = self.cfg
        self.notifier.send(
            "🏹 <b>ROBÔ ST LARGE SPREAD online</b> (ex-ST200) — movimentos longos\n"
            "Setup do Sniper no 2h (SMA 21 + zona de ouro) • 📊 volume a favor em 3 de 4 tempos (30m/2h/4h/D, com o D)\n"
            f"↩️ Contra o D: alvo na linha da SuperTrend do D, com espaço de {c.min_room_pct:g}% e {c.min_rr:g}R ou mais • "
            "🌊 A favor do D: sem alvo fixo, segue o volume • 24h • só cripto\n"
            f"Risco {c.risk_usdt:g} USDT por operação • stop na entrada em {c.breakeven_r:g}R, depois SuperTrend do 2h"
        )
        if c.scan_now_on_start:
            self.notifier.send("🧪 Varredura de TESTE (sinais não registrados):")
            self.scan(register=False)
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
        ok = bot.notifier.send("✅ ST Large Spread: teste de conexão com o Telegram.")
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
