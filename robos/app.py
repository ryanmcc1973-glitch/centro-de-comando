#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Radar Lista — diz QUAIS moedas vale abrir o gráfico agora e, para AGULHA, RESPIRO e SWEEP, um plano de referência.
A cada 5 minutos varre as moedas de maior volume da MEXC e da OKX (só criptomoedas; mínimo 30 milhões de USDT
em 24h; moedas pequenas e manipuláveis ficam de fora) (candles de 30m fechados) e manda a lista do momento.
Uma moeda entra na lista quando tem volume anormal (>= 3x a média de 20) COM pelo menos um destes sinais:
  - preço a menos de 1 ATR da SMA200 do 30m;
  - pavio comprido (>= 50% do candle), em cima ou embaixo;
  - formato de AGULHA ou RESPIRO (pullback com volume secando em zona de fibo), igual ao Radar Triagem;
  - setup SUPERTREND: rompimento das SMA 8/21 com volume, confirmação na 2ª vela e pullback na zona de ouro
    (0,5–0,618) com volume secando; só entra se o alvo na resistência do 4H/diário valer >= 100% da margem.
Uma segunda seção lista SWEEP DE LIQUIDEZ: o candle de 30m fechado passou do topo/fundo dos últimos 20 candles ou da máxima/mínima de ontem e fechou de volta para dentro, com volume >= 2x a média.
Cada linha mostra o motivo, os FVGs abertos de 2H/4H mais próximos (só informação: a faixa de preço, acima e abaixo) e um mini painel (SuperTrend 30m/2H/4H/D). A decisão e o stop são seus. Nunca ordens.
Ações, índices, commodities, forex e pré-IPO ficam de fora; a mesma moeda listada nas duas corretoras (mesmo nome
ou mesmo preço) aparece uma vez só. Listas grandes são divididas em mais de uma mensagem (limite do Telegram).
Para AGULHA, RESPIRO, SUPERTREND e SWEEP a linha traz um plano de referência (entrada, stop, TP1, TP2, alavancagem máxima e
tamanho da posição para RISCO_USDT de perda no stop). Esses planos são acompanhados: avisos de execução, TP e stop,
resumo do dia e relatório semanal, para medir se vale a pena operar os sinais. Nunca envia ordens.
Não há promessa de resultado: serve para poupar tempo de varredura.
Dependências: pip install pandas numpy requests
"""
import json
import math
import logging
import os
import re
import time
from collections import Counter

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ---------------------------------------------------------------- configuração
TOKEN = "COLE_AQUI_O_TOKEN_DO_BOTFATHER"   # bot do antigo Grécia
CHAT_ID = "COLE_AQUI_O_CHAT_ID"
NOME_ROBO = "Radar Lista"

MAX_ATIVOS = 40                    # as 40 de maior volume em cada corretora
MIN_VOLUME_24H_USDT = 30_000_000   # só moedas grandes: pelo menos 30 milhões de USDT negociados em 24h
CORRETORAS = ("OKX", "MEXC")       # moeda listada nas duas: analisada na primeira
CICLO_SEGUNDOS = 300
MAX_LINHAS = 8
COOLDOWN_HORAS = 4
HEARTBEAT_HORAS = 12
ESTADO_ARQUIVO = "radar_lista_estado.json"
LIMITE_MENSAGEM = 3900             # o Telegram recusa mensagens com mais de 4096 caracteres

# Planos de referência (AGULHA, RESPIRO e SWEEP) e acompanhamento
RISCO_USDT = 5.0                   # perda no stop usada para calcular posição, margem e lucro dos TPs
MAX_ALAVANCAGEM = 20
ENTRADA_VALIDA_MIN = 120           # a entrada vale 2 horas; depois o plano é cancelado
ACOMPANHAR_HORAS = 24              # depois de executada, a operação é acompanhada por até 24 h
MOVER_STOP_ENTRADA = True          # depois do TP1, stop na entrada
TRADES_ARQUIVO = "radar_lista_trades.json"
RELATORIO_DIA_SEMANA, RELATORIO_HORA_UTC = 6, 12   # domingo, 09:00 em Brasília

PIVOT = 3
VOL_MA = 20
NIVEIS = (0.382, 0.5, 0.618)
# RESPIRO: entrada limitada no próximo nível (0,5 se o volume do recuo <= 50% do impulso, senão 0,618),
# stop além do 0,786 e a pelo menos 1 ATR da entrada.
RESPIRO_SECO_FORTE = 0.5
RESPIRO_STOP_MIN_ATR = 1.0
IMPULSO_MIN_ATR = 3.0
TOL_ATR = 0.25
STOP_BUFFER_ATR = 0.15
RISCO_MIN, RISCO_MAX = 0.005, 0.08   # stop entre 0,5% e 8% do preço (abaixo disso o ruído derruba)
VOL_AGULHA = 3.0
VOL_LISTA = 3.0
PAVIO_MIN = 0.5
PERTO_200_ATR = 1.0
SWEEP_JANELA = 20      # candles de 30m para trás (topo/fundo recente)
VOL_SWEEP = 2.0        # volume do candle do sweep >= 2x a média
RAZAO_RESPIRO = 0.7
# Setup SUPERTREND: rompimento das SMA 8/21 com volume, confirmação na 2ª vela, pullback na zona de ouro
# (0,5–0,618) com volume secando; alvo na resistência do 4H/diário valendo >= ROE_MIN% da margem.
ST_JANELA = 30         # o rompimento precisa ter acontecido nas últimas N velas de 30m
VOL_ROMPE = 1.0        # volume da vela do rompimento >= a média de volume ("linha azul")
ZONA_OURO = (0.5, 0.618)
ROE_MIN = 100.0
# Alvo final no máximo TP2_MAX_R x o risco (o SUPERTREND fica de fora: o alvo dele é a resistência do 4H/diário).
TP2_MAX_R = 2.0
# RESPIRO só com o SuperTrend do 2H E do 4H a favor e o preço do lado certo da SMA200 do 30m.
RESPIRO_ESTRITO = True
ST_PP, ST_FATOR, ST_PERIODO = 1, 2.0, 10

MEXC_INTERVALO_MINIMO = 2.0
MEXC_ESPERAS_510 = (30, 60, 120)
OKX_INTERVALO_MINIMO = 0.1         # candles: 40 requisições a cada 2 s

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("radar_lista")
STATS = Counter()


def conta(k):
    STATS[k] += 1


# ---------------------------------------------------------------- só cripto
STABLES = {"USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDP", "BUSD", "USD1", "PYUSD", "RLUSD", "EUR", "EURI", "USDD", "AEUR"}
NAO_CRIPTO = {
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
PALAVRAS_NAO_CRIPTO = ("stock", "equit", "commodit", "metal", "forex", "fx", "index", "indice", "ipo", "tradfi", "etf")
PREFIXO_MULTIPLICADOR = re.compile(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])")


def base_normalizada(base):
    return PREFIXO_MULTIPLICADOR.sub("", base.upper())


def e_cripto(base):
    base = base.upper()
    return (bool(re.fullmatch(r"[A-Z0-9]{2,20}", base)) and base not in STABLES and "STOCK" not in base
            and base_normalizada(base) not in NAO_CRIPTO)


def marcado_nao_cripto(detalhe):
    """Procura marcas de ação/commodity/índice nos campos de categoria de um contrato."""
    for chave, valor in detalhe.items():
        if not any(k in chave.lower() for k in ("type", "plate", "categ", "zone", "tag", "concept", "sector")):
            continue
        for v in valor if isinstance(valor, (list, tuple)) else [valor]:
            if isinstance(v, str) and any(re.search(rf"(^|[^a-z]){p}", v.lower()) for p in PALAVRAS_NAO_CRIPTO):
                return True
    return False


def mesma_moeda(a, b):
    """Mesma moeda com nomes diferentes nas corretoras (ex.: PUMP na OKX, PUMPFUN na MEXC): preço quase igual
    (< 0,5%) e mesma variação em 24h (< 1,5 ponto percentual)."""
    if a["ex"].nome == b["ex"].nome or a["last"] <= 0 or b["last"] <= 0:
        return False
    return abs(a["last"] / b["last"] - 1) < 0.005 and abs(a["var"] - b["var"]) < 1.5


# ---------------------------------------------------------------- persistência
def ler_json(arq, padrao):
    try:
        with open(arq, "r", encoding="utf-8") as f:
            obj = json.load(f)
            return obj if isinstance(obj, type(padrao)) else padrao
    except (OSError, ValueError):
        return padrao


def gravar_json(arq, obj):
    tmp = arq + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, arq)


estado = ler_json(ESTADO_ARQUIVO, {})   # simbolo -> instante do último aviso


def limpar_estado():
    corte = time.time() - 2 * 86400
    for k in list(estado):
        if estado[k] < corte:
            del estado[k]


def enviar_telegram(msg):
    try:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          json={"chat_id": CHAT_ID, "text": msg}, timeout=15)
        r.raise_for_status()
        return bool(r.json().get("ok"))
    except (requests.RequestException, ValueError) as exc:
        log.error("Telegram: %s", exc)
        return False


def dividir_mensagens(cabecalho, secoes, rodape, limite=LIMITE_MENSAGEM):
    """Monta mensagens de até `limite` caracteres sem quebrar o bloco de uma moeda.

    secoes: [(titulo, [(chave, texto), ...]), ...]. Devolve [(mensagem, [chaves incluídas]), ...]."""
    msgs, atual, chaves = [], cabecalho, []
    for titulo, blocos in secoes:
        if not blocos:
            continue
        titulo_pendente = titulo
        for chave, texto in blocos:
            trecho = (titulo_pendente + "\n\n" if titulo_pendente else "") + texto
            if chaves and len(atual) + 2 + len(trecho) + 2 + len(rodape) > limite:
                msgs.append((atual + "\n\n" + rodape, chaves))
                atual, chaves = cabecalho + " (continuação)", []
                trecho = titulo + "\n\n" + texto
            atual += "\n\n" + trecho
            chaves.append(chave)
            titulo_pendente = None
    if chaves:
        msgs.append((atual + "\n\n" + rodape, chaves))
    return msgs


# ---------------------------------------------------------------- MEXC (contratos, leitura pública)
class Mexc:
    nome = "MEXC"
    URL = "https://contract.mexc.com/api/v1/contract"
    INTERVALOS = {"30m": ("Min30", 1800), "1h": ("Min60", 3600), "4h": ("Hour4", 14400), "1d": ("Day1", 86400)}

    def __init__(self):
        self.s = requests.Session()
        self.s.mount("https://", HTTPAdapter(max_retries=Retry(
            total=3, connect=3, read=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(["GET"]))))
        self.ultimo_req = 0.0
        self.liberado_em = 0.0

    def _get(self, caminho, params=None):
        for tent in range(len(MEXC_ESPERAS_510) + 1):
            espera = max(0.0, self.ultimo_req + MEXC_INTERVALO_MINIMO - time.monotonic(), self.liberado_em - time.monotonic())
            if espera:
                time.sleep(espera)
            self.ultimo_req = time.monotonic()
            try:
                r = self.s.get(self.URL + caminho, params=params, timeout=20)
                r.raise_for_status()
                p = r.json()
            except (requests.RequestException, ValueError) as exc:
                raise RuntimeError(f"MEXC {caminho}: {exc}") from exc
            if p.get("success"):
                return p.get("data")
            if str(p.get("code")) == "510" or "too frequent" in str(p.get("message", "")).lower():
                if tent < len(MEXC_ESPERAS_510):
                    self.liberado_em = time.monotonic() + MEXC_ESPERAS_510[tent]
                    continue
            raise RuntimeError(f"MEXC {caminho}: {str(p)[:200]}")
        raise RuntimeError(f"MEXC {caminho}: tentativas esgotadas")

    def mercados(self):
        """Contratos USDT ativos e só cripto: [{simbolo, base, vol, last, var, ex}]."""
        ativos = None
        try:
            ativos = {d.get("symbol") for d in self._get("/detail") or []
                      if d.get("state") == 0 and d.get("settleCoin") == "USDT" and not marcado_nao_cripto(d)}
        except RuntimeError as exc:
            log.warning("MEXC: sem a lista de contratos (%s); filtrando só pelo nome", exc)
        out = []
        for it in self._get("/ticker") or []:
            raw = it.get("symbol", "")
            if not raw.endswith("_USDT") or (ativos is not None and raw not in ativos):
                continue
            base = raw[:-5]
            if not e_cripto(base):
                continue
            try:
                out.append({"simbolo": raw, "base": base, "vol": float(it.get("amount24") or 0),
                            "last": float(it.get("lastPrice") or 0), "var": float(it.get("riseFallRate") or 0) * 100,
                            "ex": self})
            except (TypeError, ValueError):
                pass
        return out

    def klines(self, simbolo, tf, limite):
        cod, seg = self.INTERVALOS[tf]
        agora = int(time.time())
        d = self._get("/kline/" + simbolo, {"interval": cod, "start": agora - (limite + 12) * seg, "end": agora})
        chaves = ("time", "open", "high", "low", "close", "vol")
        if not isinstance(d, dict) or not all(isinstance(d.get(k), list) for k in chaves):
            raise RuntimeError(f"klines inválidas {simbolo} {tf}")
        rows = [[int(float(t)) * 1000, float(o), float(h), float(l), float(c), float(v)]
                for t, o, h, l, c, v in zip(*(d[k] for k in chaves))]
        rows.sort(key=lambda x: x[0])
        return rows[-limite:]


# ---------------------------------------------------------------- OKX (swaps USDT, leitura pública)
class Okx:
    nome = "OKX"
    URL = "https://www.okx.com/api/v5"
    INTERVALOS = {"30m": "30m", "1h": "1H", "4h": "4H", "1d": "1Dutc"}

    def __init__(self):
        self.s = requests.Session()
        self.s.mount("https://", HTTPAdapter(max_retries=Retry(
            total=3, connect=3, read=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(["GET"]))))
        self.ultimo_req = 0.0

    def _get(self, caminho, params=None):
        espera = self.ultimo_req + OKX_INTERVALO_MINIMO - time.monotonic()
        if espera > 0:
            time.sleep(espera)
        self.ultimo_req = time.monotonic()
        try:
            r = self.s.get(self.URL + caminho, params=params, timeout=20)
            r.raise_for_status()
            p = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise RuntimeError(f"OKX {caminho}: {exc}") from exc
        if str(p.get("code")) != "0":
            raise RuntimeError(f"OKX {caminho}: {str(p)[:200]}")
        return p.get("data") or []

    def mercados(self):
        instr = [i for i in self._get("/public/instruments", {"instType": "SWAP"})
                 if i.get("settleCcy") == "USDT" and i.get("state") == "live" and i.get("ctType") == "linear"]
        # instCategory "1" = cripto; se a maioria não vier assim, o campo mudou de sentido e é ignorado.
        usa_categoria = sum(str(i.get("instCategory") or "1") == "1" for i in instr) >= len(instr) / 2
        validos = {i["instId"] for i in instr
                   if not (usa_categoria and str(i.get("instCategory") or "1") != "1")
                   and not marcado_nao_cripto(i) and e_cripto(i["instId"].split("-")[0])}
        out = []
        for t in self._get("/market/tickers", {"instType": "SWAP"}):
            inst = t.get("instId", "")
            if inst not in validos:
                continue
            try:
                last, abertura = float(t.get("last") or 0), float(t.get("open24h") or 0)
                out.append({"simbolo": inst, "base": inst.split("-")[0], "vol": float(t.get("volCcy24h") or 0) * last,
                            "last": last, "var": (last / abertura - 1) * 100 if abertura > 0 else 0.0, "ex": self})
            except (TypeError, ValueError):
                pass
        return out

    def klines(self, simbolo, tf, limite):
        d = self._get("/market/candles", {"instId": simbolo, "bar": self.INTERVALOS[tf], "limit": min(limite, 300)})
        rows = [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])] for r in d]
        rows.sort(key=lambda x: x[0])
        return rows[-limite:]


# ---------------------------------------------------------------- dados e indicadores
DUR = {"30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}


def df_fechado(rows, dur_s, agora_ms=None):
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    agora_ms = agora_ms or int(time.time() * 1000)
    return df.loc[df["ts"] + dur_s * 1000 <= agora_ms].reset_index(drop=True)


def agregar_2h(h1):
    if h1.empty:
        return h1
    x = h1.copy()
    x["dt"] = pd.to_datetime(x["ts"], unit="ms", utc=True)
    x = x.set_index("dt")
    a = x.resample("2h", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "ts": "count"})
    a = a.loc[a["ts"] == 2].copy()
    a["ts"] = ((a.index - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)).astype("int64")
    return a.reset_index(drop=True)


def indicadores(df):
    df = df.copy()
    for n in (8, 21, 200):
        df[f"sma{n}"] = df["close"].rolling(n).mean()
    df["vol20"] = df["volume"].rolling(VOL_MA).mean()
    prev = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    return df


def pivot_supertrend(df, pp=ST_PP, fator=ST_FATOR, periodo=ST_PERIODO):
    """Pivot Point SuperTrend (LonesomeTheBlue), mesma lógica do indicador do TradingView."""
    h, l, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    n = len(df)
    if n < periodo + 2 * pp + 3:
        return np.zeros(n, dtype=int)
    prev = np.r_[np.nan, c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    tr[0] = h[0] - l[0]
    atr = np.full(n, np.nan)
    atr[periodo - 1] = tr[:periodo].mean()
    for i in range(periodo, n):
        atr[i] = (atr[i - 1] * (periodo - 1) + tr[i]) / periodo
    center = np.nan
    tup = np.full(n, np.nan)
    tdn = np.full(n, np.nan)
    trend = np.ones(n, dtype=int)
    for i in range(n):
        j = i - pp
        lastpp = np.nan
        if j - pp >= 0:
            jan_h, jan_l = h[j - pp:i + 1], l[j - pp:i + 1]
            if h[j] == jan_h.max() and (jan_h == h[j]).sum() == 1:
                lastpp = h[j]
            elif l[j] == jan_l.min() and (jan_l == l[j]).sum() == 1:
                lastpp = l[j]
        if not np.isnan(lastpp):
            center = lastpp if np.isnan(center) else (center * 2 + lastpp) / 3
        up = center - fator * atr[i] if not np.isnan(center) else np.nan
        dn = center + fator * atr[i] if not np.isnan(center) else np.nan
        if i == 0:
            tup[i], tdn[i] = up, dn
            continue
        tup[i] = max(up, tup[i - 1]) if (c[i - 1] > tup[i - 1] and not np.isnan(tup[i - 1]) and not np.isnan(up)) else up
        tdn[i] = min(dn, tdn[i - 1]) if (c[i - 1] < tdn[i - 1] and not np.isnan(tdn[i - 1]) and not np.isnan(dn)) else dn
        if c[i] > tdn[i - 1]:
            trend[i] = 1
        elif c[i] < tup[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    return trend


def pivots(df, janela=PIVOT):
    """Índices de topos e fundos confirmados (janela de cada lado)."""
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    n, w = len(h), 2 * janela + 1
    if n < w:
        return [], []
    from numpy.lib.stride_tricks import sliding_window_view
    idx = np.arange(janela, n - janela)
    highs = idx[h[janela:n - janela] == sliding_window_view(h, w).max(axis=1)].tolist()
    lows = idx[l[janela:n - janela] == sliding_window_view(l, w).min(axis=1)].tolist()
    return highs, lows


def espelhar(df):
    m = df.copy()
    m["open"], m["high"], m["low"], m["close"] = -df["open"], -df["low"], -df["high"], -df["close"]
    return indicadores(m)


# ---------------------------------------------------------------- cache de candles por time frame
cache = {}   # (simbolo, tf) -> (barra, df)
raw1h = {}   # simbolo -> (barra, linhas)
detectar_cache = {}


def obter(ex, simbolo, tf):
    """DataFrame com indicadores do time frame, atualizado só quando um candle novo fecha."""
    barra = int(time.time()) // DUR[tf]
    c = cache.get((simbolo, tf))
    if c and c[0] == barra:
        return c[1]
    if tf in ("1h", "2h"):
        b1 = int(time.time()) // 3600
        r = raw1h.get(simbolo)
        if not r or r[0] != b1:
            r = (b1, ex.klines(simbolo, "1h", 520))
            raw1h[simbolo] = r
        df = df_fechado(r[1], 3600)
        if tf == "2h":
            df = agregar_2h(df)
        minimo = 100
    else:
        df = df_fechado(ex.klines(simbolo, tf, 260), DUR[tf])
        minimo = 60
    df = indicadores(df) if len(df) >= minimo else None
    cache[(simbolo, tf)] = (barra, df)
    return df


# ---------------------------------------------------------------- detecção (LONG no espaço dado; SHORT = espelho)
def fibo_confluencia(H, extremo):
    """Nível (0,382/0,5/0,618) do último impulso de alta confirmado do tempo gráfico H perto do 'extremo' (mínima da agulha)."""
    if H is None or len(H) < 60:
        return None
    highs, lows = pivots(H)
    if not highs:
        return None
    ph = highs[-1]
    pls = [i for i in lows if i < ph]
    if not pls:
        return None
    PH, PL = float(H["high"].iloc[ph]), float(H["low"].iloc[pls[-1]])
    imp = PH - PL
    atr = float(H["atr"].iloc[-1])
    if not np.isfinite(atr) or imp < IMPULSO_MIN_ATR * atr:
        return None
    for r in NIVEIS:
        if abs(extremo - (PH - r * imp)) <= TOL_ATR * atr:
            return r
    return None


def detectar_agulha(df, hfs):
    """Último candle fechado de 30m é uma agulha de compra? hfs: {'2H': df, '4H': df} (no mesmo espaço)."""
    n = len(df)
    if n < 80:
        return None
    k = n - 1
    o, h, l, c, v = (df[x].to_numpy() for x in ("open", "high", "low", "close", "volume"))
    s8, s21, s200, vma, atr = (df[x].to_numpy() for x in ("sma8", "sma21", "sma200", "vol20", "atr"))
    if not all(np.isfinite(x) for x in (vma[k - 1], atr[k], s8[k - 1], s21[k - 1], s21[k])) or vma[k - 1] <= 0:
        return None
    amp = h[k] - l[k]
    if amp <= 0 or v[k] < VOL_AGULHA * vma[k - 1]:
        return None
    pavio = (min(o[k], c[k]) - l[k]) / amp
    if pavio < PAVIO_MIN:
        return None
    if not (c[k - 1] < s8[k - 1] and c[k - 1] < s21[k - 1]):
        return None
    entrada = float(c[k])
    stop = float(l[k] - STOP_BUFFER_ATR * atr[k])
    tp1 = float(s21[k])
    risco = entrada - stop
    if risco <= 0 or not (RISCO_MIN <= risco / abs(entrada) <= RISCO_MAX) or tp1 <= entrada:
        return None
    tp2 = float(s200[k]) if np.isfinite(s200[k]) and s200[k] > entrada else None
    conf = [f"{nome} {r:.3f}".replace(".", ",") for nome, H in hfs.items() for r in [fibo_confluencia(H, float(l[k]))] if r]
    return {"id": int(df["ts"].iloc[k]), "tipo": "AGULHA", "entrada": entrada, "stop_ref": stop, "tp1": tp1, "tp2": tp2,
            "vol_x": float(v[k] / vma[k - 1]), "pavio": float(pavio), "compra": float((c[k] - l[k]) / amp),
            "fibo": conf, "rr": (tp1 - entrada) / risco, "nivel": None}


def detectar_respiro(df, st_ctx):
    """Pullback de continuação (LONG: tendência de alta; o SHORT vem do espelho). st_ctx: {'2H': +-1, '4H': +-1} no mesmo espaço."""
    n = len(df)
    if n < 80:
        return None
    ctx = [nome for nome, s in st_ctx.items() if s == 1]
    if not ctx or (RESPIRO_ESTRITO and len(ctx) < len(st_ctx)):
        return None
    k = n - 1
    h, l, c, v = (df[x].to_numpy() for x in ("high", "low", "close", "volume"))
    vma, atr = df["vol20"].to_numpy(), df["atr"].to_numpy()
    s200 = df["sma200"].to_numpy()
    if RESPIRO_ESTRITO and not (np.isfinite(s200[k]) and c[k] > s200[k]):
        return None  # contra a tendência do 30m
    if not (np.isfinite(vma[k]) and np.isfinite(atr[k]) and vma[k] > 0):
        return None
    highs, lows = pivots(df)
    if not highs:
        return None
    ph = highs[-1]
    pls = [i for i in lows if i < ph]
    if not pls or k - ph < 3:
        return None
    pl = pls[-1]
    PH, PL = float(h[ph]), float(l[pl])
    if l[ph + 1:k + 1].min() <= PL or h[ph + 1:k + 1].max() > PH:
        return None
    imp = PH - PL
    if imp < IMPULSO_MIN_ATR * atr[k]:
        return None
    if (PH - c[k]) / imp < 0.236:
        return None  # o recuo ainda não começou de verdade
    vi = float(v[pl:ph + 1].mean())
    if vi <= 0:
        return None
    razao = float(v[ph + 1:k + 1].mean() / vi)
    if not (razao <= RAZAO_RESPIRO and v[k] < vma[k]):
        return None
    # Entrada no PRÓXIMO nível, esperando o preço chegar: 0,5 com o volume secando forte, senão 0,618.
    menor = float(l[ph + 1:k + 1].min())
    opcoes = (0.5, 0.618) if razao <= RESPIRO_SECO_FORTE else (0.618,)
    nivel = next((r for r in opcoes if menor > PH - r * imp and c[k] > PH - r * imp), None)
    if nivel is None:
        return None  # a zona já foi alcançada: entrada perdida
    entrada = PH - nivel * imp
    # Stop técnico: além do 0,786, e pelo menos 1 ATR longe da entrada.
    stop = float(min(PH - 0.786 * imp - STOP_BUFFER_ATR * atr[k], entrada - RESPIRO_STOP_MIN_ATR * atr[k]))
    risco = entrada - stop
    if risco <= 0 or not (RISCO_MIN <= risco / abs(entrada) <= RISCO_MAX):
        return None
    tp1, tp2 = PH, PL + 1.272 * imp
    return {"id": int(df["ts"].iloc[ph]), "tipo": "RESPIRO", "entrada": float(entrada), "stop_ref": stop, "tp1": float(tp1),
            "tp2": float(tp2), "ret": float((PH - c[k]) / imp), "nivel": nivel, "razao_vol": razao,
            "vol_x": float(v[k] / vma[k]), "ctx": ctx, "fundo": PL, "topo": PH, "rr": (tp1 - entrada) / risco}


CAMPOS_PRECO = ("entrada", "stop_ref", "tp1", "tp2", "fundo", "topo", "res")


def para_original(r):
    for ch in CAMPOS_PRECO:
        if r.get(ch) is not None:
            r[ch] = -r[ch]
    return r


def resistencias(hfs, acima_de):
    """Topos (pivôs) do 4H e do diário e a máxima da última vela fechada de cada um, acima de `acima_de`."""
    niveis = []
    for H in hfs.values():
        if H is None or len(H) < 10:
            continue
        highs, _ = pivots(H)
        niveis += [float(H["high"].iloc[i]) for i in highs]
        niveis.append(float(H["high"].iloc[-1]))
    return sorted(x for x in niveis if x > acima_de)


def detectar_supertrend(df, hfs):
    """Setup SUPERTREND (LONG no espaço dado; o SHORT vem do espelho). hfs: {'4H': df, 'D': df}.

    1. Uma vela de 30m fecha acima das SMA 8 e 21 (a anterior não fechava) com volume >= VOL_ROMPE x média.
    2. Confirmação: a 1ª vela segura acima da SMA21 e a 2ª fecha acima das duas médias.
    3. Pullback até a zona de ouro (0,5–0,618 do impulso), sem fechar abaixo de 0,786, com volume secando
       (volume do recuo <= RAZAO_RESPIRO x o do impulso e a vela atual abaixo da média).
    4. Entrada no fechamento atual (fim do pullback); stop abaixo do fundo do recuo / nível 0,786.
    5. Alvo um pouco antes da resistência mais próxima do 4H/diário; só vale se render >= ROE_MIN% da
       margem na alavancagem máxima sugerida.
    """
    n = len(df)
    if n < 80:
        return None
    k = n - 1
    h, l, c, v = (df[x].to_numpy() for x in ("high", "low", "close", "volume"))
    s8, s21, vma, atr = (df[x].to_numpy() for x in ("sma8", "sma21", "vol20", "atr"))
    if not (np.isfinite(atr[k]) and atr[k] > 0 and np.isfinite(vma[k]) and vma[k] > 0):
        return None
    teto = np.maximum(s8, s21)
    b = None
    for i in range(k - 3, max(k - ST_JANELA, 25), -1):
        if (np.isfinite(teto[i]) and np.isfinite(teto[i - 1]) and np.isfinite(vma[i - 1]) and vma[i - 1] > 0
                and c[i] > teto[i] and c[i - 1] <= teto[i - 1] and v[i] >= VOL_ROMPE * vma[i - 1]):
            b = i
            break
    if b is None or not (c[b + 1] > s21[b + 1] and c[b + 2] > teto[b + 2]):
        return None
    ini = max(0, b - 10)
    PL = float(l[ini:b + 1].min())
    p = b + int(np.argmax(h[b:k]))
    PH = float(h[p])
    if k - p < 2 or h[k] > PH:
        return None
    imp = PH - PL
    if imp < IMPULSO_MIN_ATR * atr[k]:
        return None
    nivel = lambda r: PH - r * imp
    if not (nivel(ZONA_OURO[1]) - TOL_ATR * atr[k] <= c[k] <= nivel(ZONA_OURO[0]) + TOL_ATR * atr[k]):
        return None
    if c[p + 1:k + 1].min() < nivel(0.786):
        return None
    vi, vr = float(v[b:p + 1].mean()), float(v[p + 1:k + 1].mean())
    if vi <= 0 or vr / vi > RAZAO_RESPIRO or v[k] >= vma[k]:
        return None
    entrada = float(c[k])
    stop = min(float(l[p + 1:k + 1].min()), nivel(0.786)) - STOP_BUFFER_ATR * atr[k]
    risco = entrada - stop
    if risco <= 0 or not (RISCO_MIN <= risco / abs(entrada) <= RISCO_MAX):
        return None
    acima = [x for x in resistencias(hfs, entrada) if x - entrada > 0.5 * risco]
    res = acima[0] if acima else None
    alvo = res - 0.1 * atr[k] if res is not None else PL + 1.272 * imp
    if alvo <= entrada:
        return None
    alav = alavancagem_max({"entrada": abs(entrada), "stop": abs(stop)})
    roe = (alvo - entrada) / abs(entrada) * 100 * alav
    if roe < ROE_MIN:
        return None
    tp1 = PH if entrada + 0.8 * risco <= PH < alvo else None
    return {"id": int(df["ts"].iloc[b]), "tipo": "SUPERTREND", "entrada": entrada, "stop_ref": float(stop),
            "tp1": tp1, "tp2": float(alvo), "res": res, "roe": float(roe), "alav": alav,
            "vol_rompe": float(v[b] / vma[b - 1]), "razao_vol": vr / vi, "ret": float((PH - c[k]) / imp)}


def detectar_tudo(df, d2, d4, dd=None):
    """{('AGULHA'|'RESPIRO'|'SUPERTREND', 'LONG'|'SHORT'): resultado} para o último candle fechado de 30m."""
    out = {}
    hfs = {"2H": d2, "4H": d4}
    ms = espelhar(df)
    hms = {nome: (espelhar(H) if H is not None else None) for nome, H in hfs.items()}
    stl = {nome: (int(pivot_supertrend(H)[-1]) if H is not None else 0) for nome, H in hfs.items()}
    sts = {nome: (int(pivot_supertrend(H)[-1]) if H is not None else 0) for nome, H in hms.items()}
    r = detectar_agulha(df, hfs)
    if r:
        out[("AGULHA", "LONG")] = r
    r = detectar_agulha(ms, hms)
    if r:
        out[("AGULHA", "SHORT")] = para_original(r)
    r = detectar_respiro(df, stl)
    if r:
        out[("RESPIRO", "LONG")] = r
    r = detectar_respiro(ms, sts)
    if r:
        out[("RESPIRO", "SHORT")] = para_original(r)
    sr = {"4H": d4, "D": dd}
    r = detectar_supertrend(df, sr)
    if r:
        out[("SUPERTREND", "LONG")] = r
    r = detectar_supertrend(ms, {nome: (espelhar(H) if H is not None else None) for nome, H in sr.items()})
    if r:
        out[("SUPERTREND", "SHORT")] = para_original(r)
    return out


# ---------------------------------------------------------------- painel
def seta(v):
    return "↑" if v > 0 else "↓"


def painel_tf(df):
    if df is None or len(df) < 30:
        return None
    st = int(pivot_supertrend(df)[-1])
    u = df.iloc[-1]
    vr = float(u["volume"] / u["vol20"]) if np.isfinite(u["vol20"]) and u["vol20"] > 0 else None
    return {"st": st, "m": 1 if u["sma8"] > u["sma21"] else -1, "vr": vr,
            "p200": (1 if u["close"] > u["sma200"] else -1) if np.isfinite(u["sma200"]) else 0}


def linha_painel(nome, p):
    if not p:
        return f"{nome}: sem dados"
    p200 = "—" if p["p200"] == 0 else ("acima" if p["p200"] > 0 else "abaixo")
    vr = "vol ?" if p.get("vr") is None else f"vol {p['vr']:.1f}×".replace(".", ",")
    return f"{nome}: ST {seta(p['st'])} | 8/21 {seta(p['m'])} | {p200} da 200 | {vr}"


def painel_completo(ex, simbolo):
    out = {}
    for tf in ("30m", "2h", "4h", "1d"):
        try:
            out[tf] = painel_tf(obter(ex, simbolo, tf))
        except Exception as exc:
            log.warning("painel %s %s: %s", simbolo, tf, exc)
            out[tf] = None
    return out


def resumo_btc(p):
    partes = []
    for tf, nome in (("30m", "30m"), ("2h", "2H"), ("4h", "4H"), ("1d", "D")):
        x = p.get(tf)
        partes.append(f"{nome} {seta(x['st']) if x else '?'}")
    return " | ".join(partes)


# ---------------------------------------------------------------- FVG (informativo)
FVG_JANELA = 120      # candles de 2H/4H olhados para trás
FVG_MIN_ATR = 0.3     # tamanho mínimo do vão


def fvgs_abertos(H, preco):
    """FVGs de H ainda não totalmente preenchidos: o mais próximo ACIMA e o mais próximo ABAIXO do preço.
    FVG de alta: mínima do candle i > máxima do candle i-2 (zona entre as duas). De baixa: o inverso."""
    if H is None or len(H) < 30:
        return None, None
    n = len(H)
    h, l, atr = H["high"].to_numpy(), H["low"].to_numpy(), H["atr"].to_numpy()
    acima, abaixo = None, None
    for i in range(max(2, n - FVG_JANELA), n):
        if not np.isfinite(atr[i]):
            continue
        if l[i] > h[i - 2] and (l[i] - h[i - 2]) >= FVG_MIN_ATR * atr[i]:
            baixo, topo, tipo = float(h[i - 2]), float(l[i]), "alta"
            preenchido = i + 1 < n and l[i + 1:].min() <= baixo
        elif h[i] < l[i - 2] and (l[i - 2] - h[i]) >= FVG_MIN_ATR * atr[i]:
            baixo, topo, tipo = float(h[i]), float(l[i - 2]), "baixa"
            preenchido = i + 1 < n and h[i + 1:].max() >= topo
        else:
            continue
        if preenchido:
            continue
        z = {"baixo": baixo, "topo": topo, "tipo": tipo}
        if baixo > preco and (acima is None or baixo < acima["baixo"]):
            acima = z
        elif topo < preco and (abaixo is None or topo > abaixo["topo"]):
            abaixo = z
    return acima, abaixo


def detectar_sweep(df):
    """Último candle de 30m fechado varreu um topo/fundo (liquidez) e fechou de volta para dentro?
    Níveis: máxima/mínima dos 20 candles anteriores e máxima/mínima de ontem (UTC). Volume >= 2x a média."""
    n = len(df)
    k = n - 1
    h, l, c, v = (df[x].to_numpy() for x in ("high", "low", "close", "volume"))
    vma = df["vol20"].to_numpy()
    if n < SWEEP_JANELA + 5 or not (np.isfinite(vma[k - 1]) and vma[k - 1] > 0):
        return []
    vol_x = float(v[k] / vma[k - 1])
    if vol_x < VOL_SWEEP:
        return []
    dia = pd.to_datetime(df["ts"], unit="ms", utc=True).dt.normalize()
    ontem = dia.iloc[k] - pd.Timedelta(days=1)
    m = (dia == ontem).to_numpy()
    niveis_topo = [(f"topo dos últimos {SWEEP_JANELA} candles de 30m", float(h[k - SWEEP_JANELA:k].max()))]
    niveis_fundo = [(f"fundo dos últimos {SWEEP_JANELA} candles de 30m", float(l[k - SWEEP_JANELA:k].min()))]
    if m.sum() >= 40:
        niveis_topo.append(("máxima de ontem", float(h[m].max())))
        niveis_fundo.append(("mínima de ontem", float(l[m].min())))
    out = []
    for nome, nivel in niveis_topo:
        if h[k] > nivel and c[k] < nivel:
            out.append({"lado": "topo", "nome": nome, "nivel": nivel, "extremo": float(h[k]), "fech": float(c[k]), "vol_x": vol_x})
    for nome, nivel in niveis_fundo:
        if l[k] < nivel and c[k] > nivel:
            out.append({"lado": "fundo", "nome": nome, "nivel": nivel, "extremo": float(l[k]), "fech": float(c[k]), "vol_x": vol_x})
    return out


# ---------------------------------------------------------------- planos de referência
def montar_plano(tipo, direcao, entrada, stop, candidatos):
    """Plano com 2 alvos. candidatos: preços estruturais na ordem de preferência; completa com 1R/2R."""
    sinal = 1 if direcao == "LONG" else -1
    risco = (entrada - stop) * sinal
    if risco <= 0 or not (RISCO_MIN <= risco / abs(entrada) <= RISCO_MAX):
        return None
    tps = sorted({float(t) for t in candidatos if t is not None and (t - entrada) * sinal >= 0.8 * risco},
                 key=lambda t: t * sinal)
    if tipo != "SUPERTREND":
        teto = entrada + sinal * TP2_MAX_R * risco
        tps = [t for t in tps if (teto - t) * sinal > 0.3 * risco]  # alvos estruturais longe demais saem
    for m in (1.0, 2.0, 3.0):
        if len(tps) >= 2:
            break
        if tipo != "SUPERTREND" and m > TP2_MAX_R:
            break
        alvo = entrada + sinal * m * risco
        if all(abs(alvo - t) > 0.3 * risco for t in tps):  # encaixa antes ou depois dos alvos estruturais
            tps = sorted(tps + [alvo], key=lambda t: t * sinal)
    if len(tps) < 2:
        return None
    return {"tipo": tipo, "direcao": direcao, "entrada": float(entrada), "stop": float(stop), "tps": tps[:2]}


def ajustar_ao_preco(p, preco, candidatos):
    """Se o preço atual já passou da entrada (a limitada executaria na hora), refaz o plano pelo preço real.

    Devolve o plano (igual ou recalculado) ou None se, pelo preço real, o stop fica curto demais.
    """
    if p is None or not preco or preco <= 0:
        return p
    passou = preco < p["entrada"] if p["direcao"] == "LONG" else preco > p["entrada"]
    if not passou:
        return p
    novo = montar_plano(p["tipo"], p["direcao"], preco, p["stop"], candidatos)
    if novo:
        novo["recalculado"] = True
    return novo


def alavancagem_max(plano):
    stop_pct = abs(plano["entrada"] - plano["stop"]) / plano["entrada"] * 100
    return int(max(1, min(MAX_ALAVANCAGEM, 100 // (2 * stop_pct + 1))))


def plano_sweep(df, z):
    """Sweep de topo -> SHORT; de fundo -> LONG. Stop além do pavio, alvos no meio e no outro lado da faixa recente.

    Devolve (plano, motivo): sem plano, o motivo explica por quê (stop largo ou curto demais)."""
    k = len(df) - 1
    atr = float(df["atr"].iloc[k])
    recente = df.iloc[k - SWEEP_JANELA:k]
    topo, fundo = float(recente["high"].max()), float(recente["low"].min())
    meio = (topo + fundo) / 2
    if z["lado"] == "topo":
        direcao, stop, alvos = "SHORT", z["extremo"] + STOP_BUFFER_ATR * atr, [meio, fundo]
    else:
        direcao, stop, alvos = "LONG", z["extremo"] - STOP_BUFFER_ATR * atr, [meio, topo]
    plano = montar_plano("SWEEP", direcao, z["fech"], stop, alvos)
    if plano:
        return plano, None
    dist = abs(z["fech"] - stop) / z["fech"] * 100
    if dist > RISCO_MAX * 100:
        return None, (f"sem plano: o stop ficaria a {br(dist, 1)}% da entrada (máximo {br(RISCO_MAX * 100, 0)}%), "
                      "largo demais para uma relação risco/retorno boa")
    return None, f"sem plano: o stop ficaria a {br(dist, 2)}% da entrada, curto demais (ruído derruba)"


def sweep_contra_tendencia(plano, painel):
    """Motivo para não montar o plano do SWEEP quando o SuperTrend do 4H e do diário estão os dois contra."""
    st = [painel.get(tf, {}).get("st") if painel.get(tf) else None for tf in ("4h", "1d")]
    contra = -1 if plano["direcao"] == "LONG" else 1
    if all(s == contra for s in st):
        lado = "baixa" if contra < 0 else "alta"
        return f"sem plano: SWEEP contra a tendência (SuperTrend do 4H e do diário em {lado})"
    return None


def br(x, casas=2):
    """Número com vírgula decimal (porcentagens, R e USDT); preços ficam como em fmt_preco."""
    return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(alvo, entrada):
    v = (alvo - entrada) / entrada * 100
    return ("+" if v >= 0 else "") + br(v) + "%"


def linhas_plano(p, ativo_base):
    e, risco = p["entrada"], abs(p["entrada"] - p["stop"])
    alav = alavancagem_max(p)
    tamanho = RISCO_USDT * e / risco
    ordem = "BUY LIMIT" if p["direcao"] == "LONG" else "SELL LIMIT"
    tps = " | ".join(f"TP{i} {fmt_preco(t)} ({fmt_pct(t, e)} • {br(abs(t - e) / risco, 1)}R • "
                     f"+{br(RISCO_USDT * abs(t - e) / risco)} USDT)" for i, t in enumerate(p["tps"], 1))
    aviso = " (recalculado pelo preço atual)" if p.get("recalculado") else ""
    return (f"\n   📌 Plano {p['tipo']} {p['direcao']}{aviso}: {ordem} {fmt_preco(e)} | stop {fmt_preco(p['stop'])} "
            f"({fmt_pct(p['stop'], e)} • −{br(RISCO_USDT)} USDT)"
            f"\n   ✅ {tps}"
            f"\n   ⚙️ alav. máx. {alav}x • posição {br(tamanho)} USDT ({fmt_qtd(tamanho / e)} {ativo_base}) • "
            f"margem {br(tamanho / alav)} USDT • vale {ENTRADA_VALIDA_MIN // 60} h"
            + (f"\n   🔢 Na MEXC: entrada {fmt_mexc(e)} • stop {fmt_mexc(p['stop'])} • "
               + " • ".join(f"TP{i} {fmt_mexc(t)}" for i, t in enumerate(p["tps"], 1)) if e < 0.0001 else ""))


# ---------------------------------------------------------------- acompanhamento dos planos
TF_MS = 1800 * 1000
trades = ler_json(TRADES_ARQUIVO, {"trades": {}, "resumos": [], "relatorios": []})


def novo_trade(s, p, criado_ms):
    return {"id": f"{s['simbolo']}:{p['tipo']}:{p['direcao']}:{criado_ms}", "ativo": s["ativo"], "simbolo": s["simbolo"],
            "ex": s["ex_nome"], "tipo": p["tipo"], "direcao": p["direcao"], "entrada": p["entrada"], "stop": p["stop"],
            "stop_atual": p["stop"], "tps": p["tps"], "risco_usdt": RISCO_USDT, "criado_ms": criado_ms,
            "valido_ate_ms": criado_ms + ENTRADA_VALIDA_MIN * 60_000, "status": "PENDENTE", "resultado": None,
            "tp_hits": 0, "exec_ms": None, "saida": None, "ultima_vela": -1}


def avancar(t, velas):
    """Processa velas de 30m fechadas novas. Devolve eventos [(evento, preço)]. Stop e alvo na mesma vela: stop."""
    eventos = []
    longo = t["direcao"] == "LONG"
    for ts, o, h, l, c, _ in velas:
        if ts < t["criado_ms"] or ts <= t["ultima_vela"]:
            continue
        t["ultima_vela"] = ts
        if t["status"] == "PENDENTE":
            if ts >= t["valido_ate_ms"]:
                t.update(status="ENCERRADO", resultado="EXPIRADO")
                eventos.append(("EXPIRADO", None))
                break
            if not (l <= t["entrada"] if longo else h >= t["entrada"]):
                continue
            t.update(status="ATIVO", exec_ms=ts)
            eventos.append(("ENTRADA", t["entrada"]))
            if l <= t["stop"] if longo else h >= t["stop"]:
                t.update(status="ENCERRADO", resultado="STOP", saida=t["stop"])
                eventos.append(("STOP", t["stop"]))
                break
            continue
        stop = t["stop_atual"]
        if l <= stop if longo else h >= stop:
            zero = t["tp_hits"] > 0 and stop == t["entrada"]
            t.update(status="ENCERRADO", resultado="ZERO" if zero else "STOP", saida=stop)
            eventos.append(("ZERO" if zero else "STOP", stop))
            break
        while t["tp_hits"] < len(t["tps"]):
            alvo = t["tps"][t["tp_hits"]]
            if not (h >= alvo if longo else l <= alvo):
                break
            t["tp_hits"] += 1
            eventos.append((f"TP{t['tp_hits']}", alvo))
            if t["tp_hits"] == 1 and MOVER_STOP_ENTRADA:
                t["stop_atual"] = t["entrada"]
        if t["tp_hits"] == len(t["tps"]):
            t.update(status="ENCERRADO", resultado=f"TP{t['tp_hits']}", saida=t["tps"][-1])
            break
        if ts + TF_MS >= t["exec_ms"] + ACOMPANHAR_HORAS * 3_600_000:
            t.update(status="ENCERRADO", resultado="TEMPO", saida=c)
            eventos.append(("TEMPO", c))
            break
    return eventos


def msg_evento(t, evento, preco):
    cab = f"👀 {NOME_ROBO} • {t['ativo']} {t['tipo']} {t['direcao']}"
    if evento == "ENTRADA":
        txt = f"📥 Entrada executada em {fmt_preco(preco)}"
    elif evento == "EXPIRADO":
        txt = f"⌛ Entrada em {fmt_preco(t['entrada'])} não executou em {ENTRADA_VALIDA_MIN // 60} h. Cancele a ordem."
    else:
        rotulo = {"STOP": "🛑 Stop atingido", "ZERO": "⚖️ Saída no zero a zero (após TP1)",
                  "TEMPO": "⏱ Encerrado por tempo"}.get(evento, f"✅ {evento} atingido")
        txt = f"{rotulo} em {fmt_preco(preco)} ({fmt_pct(preco, t['entrada'])})"
        if evento == "TP1" and MOVER_STOP_ENTRADA:
            txt += "\nStop movido para a entrada."
    return f"{cab}\n{txt}"


def r_realizado(t):
    """R na gestão do robô: metade em cada TP, stop na entrada depois do TP1. None se não executou ou está aberto."""
    if t["status"] != "ENCERRADO" or t["exec_ms"] is None:
        return None
    e, risco = t["entrada"], abs(t["entrada"] - t["stop"])
    sinal = 1 if t["direcao"] == "LONG" else -1
    rr = [sinal * (tp - e) / risco for tp in t["tps"]]
    parte = 1 / len(rr)
    acertos = min(t["tp_hits"], len(rr))
    r = sum(rr[:acertos]) * parte
    resto = 1 - acertos * parte
    if resto > 1e-9 and t["saida"] is not None:
        r += resto * sinal * (t["saida"] - e) / risco
    return r


def acompanhar(corretoras):
    abertos = [t for t in trades["trades"].values() if t["status"] != "ENCERRADO"]
    if not abertos:
        return
    por_nome = {ex.nome: ex for ex in corretoras}
    agora_ms = int(time.time() * 1000)
    for t in abertos:
        ex = por_nome.get(t["ex"])
        if ex is None:
            continue
        try:
            velas = [v for v in ex.klines(t["simbolo"], "30m", 60) if v[0] + TF_MS <= agora_ms]
        except Exception as exc:
            log.warning("acompanhar %s: %s", t["simbolo"], exc)
            continue
        for evento, preco in avancar(t, velas):
            enviar_telegram(msg_evento(t, evento, preco))
    gravar_json(TRADES_ARQUIVO, trades)


def resumo_dia(dia, lista):
    if not lista:
        return None
    linhas = [f"👀 {NOME_ROBO} — resumo dos planos de {dia}"]
    rs = [r for r in (r_realizado(t) for t in lista) if r is not None]
    ganhos = sum(r * t.get("risco_usdt", RISCO_USDT) for t in lista for r in [r_realizado(t)] if r is not None)
    linhas.append(f"Planos: {len(lista)} • Executados: {sum(t['exec_ms'] is not None for t in lista)} • "
                  f"Encerrados: {len(rs)} • Resultado: {sinalizado(sum(rs))}R ({sinalizado(ganhos, 2)} USDT)")
    for t in lista:
        tag = t["resultado"] or t["status"]
        linhas.append(f"• {t['ativo']} {t['tipo']} {t['direcao']} — {tag}")
    return "\n".join(linhas)


def sinalizado(x, casas=1):
    return ("+" if x >= 0 else "") + br(x, casas)


def relatorio_semana(agora_ms):
    semana = [t for t in trades["trades"].values() if t["criado_ms"] >= agora_ms - 7 * 86_400_000]
    cab = f"📊 {NOME_ROBO} — relatório semanal dos planos"
    fechados = [(t, r) for t in semana for r in [r_realizado(t)] if r is not None]
    if not fechados:
        return f"{cab}\nPlanos: {len(semana)} • ainda sem operações encerradas para medir."
    rs = [r for _, r in fechados]
    usdt = sum(r * t.get("risco_usdt", RISCO_USDT) for t, r in fechados)
    linhas = [cab, f"Planos: {len(semana)} • Executados: {sum(t['exec_ms'] is not None for t in semana)} • "
                   f"Encerrados: {len(fechados)}",
              f"✅ Acerto: {sum(r > 0 for r in rs) / len(rs) * 100:.0f}% • Resultado: {sinalizado(sum(rs))}R "
              f"({sinalizado(usdt, 2)} USDT)", "", "Por tipo"]
    for tipo in ("AGULHA", "RESPIRO", "SUPERTREND", "SWEEP"):
        g = [r for t, r in fechados if t["tipo"] == tipo]
        if g:
            linhas.append(f"{tipo}: {len(g)} • acerto {sum(r > 0 for r in g) / len(g) * 100:.0f}% • {sinalizado(sum(g))}R")
    por_moeda = {}
    for t, r in fechados:
        por_moeda.setdefault(t["ativo"], []).append(r)
    ranking = sorted(por_moeda.items(), key=lambda item: sum(item[1]), reverse=True)
    linha = lambda ativo, rs: f"{ativo}: {len(rs)} • {sinalizado(sum(rs))}R"
    if len(ranking) <= 8:
        linhas += ["", "Por moeda"] + [linha(a, rs) for a, rs in ranking]
    else:
        linhas += (["", "Melhores moedas"] + [linha(a, rs) for a, rs in ranking[:4]]
                   + ["Piores moedas"] + [linha(a, rs) for a, rs in ranking[-4:]])
    linhas += ["", "Gestão simulada: metade em cada TP e stop na entrada após o TP1; sem taxas."]
    return "\n".join(linhas)


def rotinas_diarias(agora=None):
    """Resumo do dia UTC anterior (às 21:00 de Brasília) e relatório de domingo. Limpa planos antigos."""
    agora = agora or time.time()
    agora_ms = int(agora * 1000)
    hoje = time.strftime("%Y-%m-%d", time.gmtime(agora))
    ontem = time.strftime("%Y-%m-%d", time.gmtime(agora - 86400))
    if ontem not in trades["resumos"]:
        lista = [t for t in trades["trades"].values() if time.strftime("%Y-%m-%d", time.gmtime(t["criado_ms"] / 1000)) == ontem]
        texto = resumo_dia(ontem, lista)
        if texto:
            enviar_telegram(texto)
        trades["resumos"] = (trades["resumos"] + [ontem])[-30:]
    g = time.gmtime(agora)
    semana = time.strftime("%G-W%V", g)
    if g.tm_wday == RELATORIO_DIA_SEMANA and g.tm_hour >= RELATORIO_HORA_UTC and semana not in trades["relatorios"]:
        enviar_telegram(relatorio_semana(agora_ms))
        trades["relatorios"] = (trades["relatorios"] + [semana])[-30:]
    corte = agora_ms - 15 * 86_400_000
    trades["trades"] = {k: t for k, t in trades["trades"].items() if t["status"] != "ENCERRADO" or t["criado_ms"] >= corte}
    gravar_json(TRADES_ARQUIVO, trades)
    return hoje


# ---------------------------------------------------------------- avaliação de um ativo
def avaliar(ex, simbolo, preco, base=None):
    df = obter(ex, simbolo, "30m")
    if df is None or len(df) < 80:
        conta("sem_hist")
        return None
    conta("analisado")
    k = len(df) - 1
    o, h, l, c, v = (df[x].to_numpy() for x in ("open", "high", "low", "close", "volume"))
    vma, atr, s200 = df["vol20"].to_numpy(), df["atr"].to_numpy(), df["sma200"].to_numpy()
    if not (np.isfinite(vma[k - 1]) and vma[k - 1] > 0 and np.isfinite(atr[k]) and atr[k] > 0):
        return None
    vol_x = float(v[k] / vma[k - 1])
    amp = h[k] - l[k]
    pav_baixo = float((min(o[k], c[k]) - l[k]) / amp) if amp > 0 else 0.0
    pav_cima = float((h[k] - max(o[k], c[k])) / amp) if amp > 0 else 0.0
    perto200 = bool(np.isfinite(s200[k]) and abs(c[k] - s200[k]) <= PERTO_200_ATR * atr[k])
    motivos = []
    if vol_x >= VOL_LISTA:
        if perto200:
            lado = "acima" if c[k] > s200[k] else "abaixo"
            motivos.append(f"perto da SMA200 do 30m ({lado})")
        if pav_baixo >= PAVIO_MIN:
            motivos.append(f"pavio embaixo {pav_baixo * 100:.0f}% (rejeição de queda)")
        if pav_cima >= PAVIO_MIN:
            motivos.append(f"pavio em cima {pav_cima * 100:.0f}% (rejeição de alta)")
    barra = int(time.time()) // DUR["30m"]
    res = detectar_cache.get(simbolo)
    if not res or res[0] != barra:
        res = (barra, detectar_tudo(df, obter(ex, simbolo, "2h"), obter(ex, simbolo, "4h"), obter(ex, simbolo, "1d")))
        detectar_cache[simbolo] = res
    planos = []
    for (tipo, direcao), r in res[1].items():
        conta(tipo.lower() + "_" + direcao.lower())
        candidatos = [r.get("tp1"), r.get("tp2")]
        p = ajustar_ao_preco(montar_plano(tipo, direcao, r["entrada"], r["stop_ref"], candidatos), preco, candidatos)
        if p:
            planos.append(p)
        if tipo == "AGULHA":
            fibo = f", fibo {' e '.join(r['fibo'])}" if r["fibo"] else ""
            motivos.append(f"formato de AGULHA {direcao}{fibo}")
        elif tipo == "SUPERTREND":
            lado = "resistência" if direcao == "LONG" else "suporte"
            alvo = f"{lado} 4H/D em {fmt_preco(r['res'])}" if r["res"] is not None else "extensão 1,272 do impulso"
            motivos.append(f"SUPERTREND {direcao}: rompeu SMA 8/21 com volume {br(r['vol_rompe'], 1)}×, confirmou "
                           f"e fez pullback na zona de ouro (volume do recuo {br(r['razao_vol'])}× o do impulso); "
                           f"alvo {alvo}, ≈{r['roe']:.0f}% da margem a {r['alav']}x")
        else:
            nv = {0.382: "0,382", 0.5: "0,5", 0.618: "0,618"}[r["nivel"]]
            motivos.append(f"RESPIRO {direcao}: ordem limitada no fibo {nv} (esperar o preço chegar), stop além do 0,786; "
                           f"volume do recuo {r['razao_vol']:.2f}× o do impulso".replace(".", ","))
    sweeps = detectar_sweep(df)
    if not motivos and not sweeps:
        return None
    tentativas = [plano_sweep(df, z) for z in sweeps]
    planos_sweep = [p for p, _ in tentativas if p]
    motivo_sweep = next((m for _, m in tentativas if m), None)
    fvgs = []
    for nome in ("2h", "4h"):
        try:
            a, b = fvgs_abertos(obter(ex, simbolo, nome), preco)
        except Exception as exc:
            log.warning("fvg %s %s: %s", simbolo, nome, exc)
            a = b = None
        for z in (a, b):
            if z:
                fvgs.append((nome.upper(), z))
    base = base or re.split(r"[-_]", simbolo)[0]
    painel = painel_completo(ex, simbolo)
    contra = sweep_contra_tendencia(planos_sweep[0], painel) if planos_sweep else None
    if contra:
        planos_sweep, motivo_sweep = [], contra
    return {"ativo": f"{base}/USDT ({ex.nome})", "simbolo": simbolo, "preco": preco, "vol_x": vol_x,
            "motivos": motivos, "sweeps": sweeps, "fvgs": fvgs, "painel": painel,
            "base": base_normalizada(base), "ex_nome": ex.nome, "vela_ms": int(df["ts"].iloc[k]),
            "plano": planos[0] if planos else None, "plano_sweep": planos_sweep[0] if planos_sweep else None,
            "sem_plano_sweep": None if planos_sweep else motivo_sweep}


def fmt_preco(p):
    """Preço por extenso (sem notação científica), com até 8 algarismos significativos: 0.0000050422, 71.861956."""
    if not p or not math.isfinite(p):
        return f"{p}"
    casas = max(0, 8 - int(math.floor(math.log10(abs(p)))) - 1)
    txt = f"{p:.{casas}f}"
    return txt.rstrip("0").rstrip(".") if "." in txt else txt


def fmt_mexc(p):
    """Como a MEXC mostra preços muito pequenos (5 algarismos): 0.0000050422 -> 0.0{5}50422."""
    casas = min(12, 4 - int(math.floor(math.log10(abs(p)))))
    dec = f"{abs(p):.{casas}f}"[2:]
    zeros = len(dec) - len(dec.lstrip("0"))
    return f"0.0{{{zeros}}}{dec[zeros:]}"


def fmt_qtd(q):
    """Quantidade de moedas: 32.316.900 PEPE em vez de 3.23169e+07."""
    return f"{q:,.0f}".replace(",", ".") if q >= 1000 else f"{q:.6g}"


def linha_sweep(z):
    verbo = "abaixo" if z["lado"] == "topo" else "acima"
    txt = (f"   - SWEEP de {z['lado']}: passou do {z['nome']} (nível {fmt_preco(z['nivel'])}), foi até {fmt_preco(z['extremo'])} "
           f"e fechou de volta {verbo}, em {fmt_preco(z['fech'])} | volume {z['vol_x']:.1f}".replace(".", ",") + "× a média")
    return txt


def linha_moeda(s, sweep=False):
    p = s["painel"]
    sts = " ".join(f"{n} {seta(p[t]['st']) if p.get(t) else '?'}" for t, n in (("30m", "30m"), ("2h", "2H"), ("4h", "4H"), ("1d", "D")))
    vol2 = p.get("2h", {}).get("vr") if p.get("2h") else None
    vol4 = p.get("4h", {}).get("vr") if p.get("4h") else None
    vtxt = " | ".join(x for x in (f"vol 30m {s['vol_x']:.1f}×",
                                  f"2H {vol2:.1f}×" if vol2 else "", f"4H {vol4:.1f}×" if vol4 else "") if x).replace(".", ",")
    fv = "".join(f"\n   FVG {nome} de {z['tipo']} aberto na altura de {fmt_preco(z['baixo'])} a {fmt_preco(z['topo'])}"
                 for nome, z in s.get("fvgs", []))
    linhas = [linha_sweep(z) for z in s["sweeps"]] if sweep else [f"   - {m}" for m in s["motivos"]]
    plano = s.get("plano_sweep" if sweep else "plano")
    pl = linhas_plano(plano, s.get("base", "")) if plano else ""
    if sweep and not plano and s.get("sem_plano_sweep"):
        pl = f"\n   ℹ️ {s['sem_plano_sweep']}"
    return (f"• {s['ativo']}  preço {fmt_preco(s['preco'])}\n" + "\n".join(linhas) + pl + fv
            + f"\n   {vtxt}\n   SuperTrend: {sts}")


# ---------------------------------------------------------------- universo
def montar_lista(corretoras):
    """As MAX_ATIVOS moedas de maior volume de cada corretora, só cripto, sem repetir a mesma moeda."""
    por_corretora = {}
    for ex in corretoras:
        try:
            ms = [m for m in ex.mercados() if m["vol"] >= MIN_VOLUME_24H_USDT and m["last"] > 0]
        except Exception as exc:
            log.warning("%s: falha ao listar mercados: %s", ex.nome, exc)
            continue
        por_corretora[ex.nome] = sorted(ms, key=lambda m: m["vol"], reverse=True)[:MAX_ATIVOS]
    lista, vistos = [], set()
    for ex in corretoras:
        for m in por_corretora.get(ex.nome, []):
            base = base_normalizada(m["base"])
            if base in vistos or any(mesma_moeda(m, u) for u in lista):
                continue
            vistos.add(base)
            lista.append(m)
    return lista


# ---------------------------------------------------------------- varredura
def varrer(corretoras, ex_btc):
    lista = montar_lista(corretoras)
    btc = resumo_btc(painel_completo(ex_btc, "BTC_USDT" if ex_btc.nome == "MEXC" else "BTC-USDT-SWAP"))
    achados = []
    for m in lista:
        conta("ativos")
        try:
            s = avaliar(m["ex"], m["simbolo"], m["last"], m["base"])
        except Exception as exc:
            log.warning("avaliar %s: %s", m["simbolo"], exc)
            continue
        if s:
            achados.append(s)
    agora = time.time()
    cd = COOLDOWN_HORAS * 3600
    sec_vol = [s for s in achados if s["motivos"] and agora - estado.get(s["simbolo"], 0) > cd]
    sec_sweep = [s for s in achados if s["sweeps"] and agora - estado.get(s["simbolo"] + "|sweep", 0) > cd]
    if not sec_vol and not sec_sweep:
        return 0
    sec_vol.sort(key=lambda s: (-len(s["motivos"]), -s["vol_x"]))
    sec_sweep.sort(key=lambda s: -s["sweeps"][0]["vol_x"])
    sec_vol, sec_sweep = sec_vol[:MAX_LINHAS], sec_sweep[:MAX_LINHAS]
    mensagens = dividir_mensagens(
        f"👀 {NOME_ROBO} | moedas para abrir o gráfico agora (30m fechado)",
        [("━━ VOLUME ANORMAL ━━", [(s["simbolo"], linha_moeda(s)) for s in sec_vol]),
         ("━━ SWEEP DE LIQUIDEZ ━━\n(preço varreu um topo/fundo e voltou: possível caça de stops)",
          [(s["simbolo"] + "|sweep", linha_moeda(s, True)) for s in sec_sweep])],
        f"BTC: {btc}\nPlanos são referência e são acompanhados para medir; a decisão é sua. Não é ordem.")
    por_chave = {s["simbolo"]: (s, s.get("plano")) for s in sec_vol}
    por_chave.update({s["simbolo"] + "|sweep": (s, s.get("plano_sweep")) for s in sec_sweep})
    enviados = 0
    for texto, chaves in mensagens:
        if not enviar_telegram(texto):
            continue  # só as moedas desta mensagem ficam sem cooldown e voltam na próxima varredura
        for chave in chaves:
            estado[chave] = agora
            conta("sweeps" if chave.endswith("|sweep") else "avisos")
            s, plano = por_chave[chave]
            ja_aberto = any(t["simbolo"] == s["simbolo"] and t["status"] != "ENCERRADO" for t in trades["trades"].values())
            if plano and not ja_aberto:
                t = novo_trade(s, plano, s["vela_ms"] + TF_MS)
                trades["trades"][t["id"]] = t
        enviados += len(chaves)
    if enviados:
        gravar_json(ESTADO_ARQUIVO, estado)
        gravar_json(TRADES_ARQUIVO, trades)
        log.info("Lista enviada: %d moedas em %d mensagem(ns)", enviados, len(mensagens))
    return enviados


def enviar_resumo(ciclos):
    st = dict(STATS)
    STATS.clear()
    g = lambda k: st.get(k, 0)
    enviar_telegram(f"💓 {NOME_ROBO} vivo\nVerificações: {ciclos}\nAtivos verificados: {g('ativos')}\n"
                    f"Moedas sinalizadas: {g('avisos')} | com sweep: {g('sweeps')}\n"
                    f"Agulhas: LONG {g('agulha_long')} | SHORT {g('agulha_short')} | Respiros: LONG {g('respiro_long')} | SHORT {g('respiro_short')}")


def main():
    log.info("%s iniciando", NOME_ROBO)
    disponiveis = {"OKX": Okx, "MEXC": Mexc}
    corretoras = [disponiveis[n]() for n in CORRETORAS if n in disponiveis]
    ex_btc = next((ex for ex in corretoras if ex.nome == "MEXC"), corretoras[0])
    enviar_telegram(f"🤖 {NOME_ROBO} online | a cada 5 min olha as moedas líquidas da {' e da '.join(CORRETORAS)} (só cripto) "
                    "e manda só a lista do que merece abrir o gráfico "
                    "(volume anormal perto da SMA200, pavio comprido, agulha, respiro, supertrend ou sweep). "
                    "AGULHA, RESPIRO, SUPERTREND e SWEEP "
                    f"vêm com plano de referência (risco {RISCO_USDT:.0f} USDT, 2 TPs), acompanhado até o fim. Nunca ordens.")
    ciclos, ult_resumo, ult_erro = 0, time.time(), 0.0
    while True:
        try:
            acompanhar(corretoras)
            varrer(corretoras, ex_btc)
            rotinas_diarias()
            ciclos += 1
            limpar_estado()
        except Exception as exc:
            log.exception("Erro na varredura")
            if time.time() - ult_erro > 3600:
                enviar_telegram(f"⚠️ {NOME_ROBO}: falha na varredura\n{str(exc)[:300]}")
                ult_erro = time.time()
        if time.time() - ult_resumo >= HEARTBEAT_HORAS * 3600:
            enviar_resumo(ciclos)
            ciclos, ult_resumo = 0, time.time()
        time.sleep(CICLO_SEGUNDOS)


if __name__ == "__main__":
    main()
