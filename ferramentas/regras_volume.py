"""Regras de volume de 04/12 para o setup da SMA 21 (Radar BTC e ST Large Spread; o Sniper fica como está).

Uso: from regras_volume import aplicar; novo_codigo = aplicar(codigo_da_estrategia)

Motivo: na queda do BTC de 03-04/12 (59k -> 47k) os robôs não alertaram nenhum dos pullbacks porque
  1) a vela que cruzou a SMA 21 e a seguinte tiveram volume abaixo da média; o volume forte veio 2 a 5 velas depois;
  2) os pullbacks tiveram volume (2,1x a 2,6x no 2h), e o setup clássico descarta pullback com volume.
Regras novas:
  1) o rompimento vale se o volume na linha azul aparecer até `breakout_grace` velas depois do cruzamento,
     com as duas primeiras velas fechando além da SMA 21 e sem voltar para trás dela antes do volume;
  2) com `pullback_volume`, a média de volume do recuo pode passar de `dry_max` (70%) da média do impulso
     (essa média fica diluída quando o rompimento foi lento). Continuam valendo as travas por vela: a última vela
     abaixo da linha azul, nenhuma vela do recuo na linha azul ou acima e a maior delas abaixo de metade da maior
     vela do impulso. (Soltar também essas travas foi testado e piorou: SOL de +0,5R para -4,9R em novembro.)
O sinal guarda em details["novo"] quais regras novas foram usadas, para o relatório comparar.
"""
import re

OLD_BREAKOUT = '''def _breakout(cs, s21, vma, window, vol_mult):
    """Último rompimento confirmado (no espaço de compra) nas últimas `window` velas; índice ou None."""
    k = len(cs) - 1
    for b in range(k - 1, max(k - window, 21), -1):
        if None in (s21[b], s21[b - 1], s21[b + 1], vma[b], vma[b + 1]) or vma[b] <= 0:
            continue
        if (cs[b][C] > s21[b] and cs[b - 1][C] <= s21[b - 1] and cs[b][V] >= vol_mult * vma[b]
                and cs[b + 1][C] > s21[b + 1] and cs[b + 1][V] >= vol_mult * vma[b + 1]):
            return b
    return None
'''

NEW_BREAKOUT = '''def _breakout(cs, s21, vma, window, vol_mult, grace=0):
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
'''

REPLACEMENTS = [
    (OLD_BREAKOUT, NEW_BREAKOUT),
    ('def active_setup(candles, window=60, vol_mult=1.0):', 'def active_setup(candles, window=60, vol_mult=1.0, grace=0):'),
    ('        b = _breakout(space, s21, vma, window, vol_mult)\n',
     '        b = _breakout(space, s21, vma, window, vol_mult, grace)\n'),
    ('    s = active_setup(c30, cfg.trigger_window, cfg.vol_mult)\n',
     '    s = active_setup(c30, cfg.trigger_window, cfg.vol_mult, cfg.breakout_grace)\n'),
    ('active_setup(htf[tf], cfg.htf_window, cfg.vol_mult)', 'active_setup(htf[tf], cfg.htf_window, cfg.vol_mult, cfg.breakout_grace)'),
    ('''    if s.vol_ratio > cfg.dry_max:
        note(f"{tag}: volume médio do recuo {s.vol_ratio:.2f}× o do impulso (máx. {cfg.dry_max:g})")
        return None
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
''', '''    novo = []  # regras de 04/12 usadas neste sinal (o relatório compara com as clássicas)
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
'''),
]


def aplicar(src):
    for old, new in REPLACEMENTS:
        n = src.count(old)
        if n != 1:
            raise SystemExit(f"regras_volume: trecho encontrado {n} vez(es) (esperado 1): {old[:70]!r}")
        src = src.replace(old, new)
    # o sinal leva a lista para o alerta, o registro e o relatório
    src, n = re.subn(r'"breakout_ms": (\w+)\.breakout_ms,', r'"breakout_ms": \1.breakout_ms, "novo": \1.novo,', src)
    if n != 1:
        raise SystemExit("regras_volume: details do sinal não encontrado")
    return src
