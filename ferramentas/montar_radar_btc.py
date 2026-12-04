"""Monta robos/radar_btc.py juntando as estratégias do Sniper e do SuperTrend 200.

Uso (na raiz do projeto):  python3 ferramentas/montar_radar_btc.py

Lê robos/robo_sniper.py e robos/arquivo/robo_st200_v1.py (o ST200 original, guardado em 03/12), copia as seções de
corretoras, estratégia, acompanhamento, relatório e mensagens, renomeia o que colide entre os dois
(ex.: Signal -> StSignal no ST200), aplica na cópia do Sniper as regras de volume de 04/12
(ferramentas/regras_volume.py) e acrescenta a configuração e o programa principal do Radar BTC
(ferramentas/radar_btc_main.py). O resultado não tem tokens: preencha TOKEN/CHAT_ID antes de instalar.
"""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from regras_volume import aplicar as regras_volume  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
SN = (RAIZ / "robos/robo_sniper.py").read_text(encoding="utf-8")
ST = (RAIZ / "robos/arquivo/robo_st200_v1.py").read_text(encoding="utf-8")
MAIN = (RAIZ / "ferramentas/radar_btc_main.py").read_text(encoding="utf-8")


def section(src, name):
    """Texto de uma seção do arquivo único ("# NOME" entre linhas de ====)."""
    lines = src.splitlines(keepends=True)
    start = lines.index(f"# {name}\n") + 2
    end = next(i for i in range(start, len(lines)) if re.fullmatch(r"# [A-Z]+\n", lines[i])) - 1
    return "".join(lines[start:end]).strip("\n") + "\n"


def drop_and_pick(src, drop=(), keep=None):
    """Remove (ou mantém só) definições de topo pelo nome."""
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    out, last = [], 0
    for node in tree.body:
        names = set()
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names = {node.name}
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                names |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
        start = (node.decorator_list[0].lineno if getattr(node, "decorator_list", None) else node.lineno) - 1
        remove = (names & set(drop)) if keep is None else not (names & set(keep))
        if remove:
            out.append("".join(lines[last:start]))
            last = node.end_lineno
    out.append("".join(lines[last:]))
    return re.sub(r"\n{3,}", "\n\n\n", "".join(out))


def rename(src, mapping):
    for old, new in mapping.items():
        src = re.sub(rf"\b{re.escape(old)}\b", new, src)
    return src


def methods(src, class_name, wanted):
    """Código dos métodos pedidos de uma classe (com a indentação original)."""
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    parts = []
    for n in cls.body:
        if isinstance(n, ast.FunctionDef) and n.name in wanted:
            parts.append("".join(lines[n.lineno - 1:n.end_lineno]))
    return "\n".join(parts)


# ---------------------------------------------------------------- peças
exchanges = section(ST, "EXCHANGES")  # a do ST200 já tem 6h; o resto é igual ao do Sniper
sn_strategy = regras_volume(section(SN, "STRATEGY"))  # regras de volume de 04/12 (o robô Sniper não muda)
st_strategy = drop_and_pick(section(ST, "STRATEGY"),
                            drop=("sma", "atr", "mirror", "suggested_leverage", "position_plan", "T", "O", "H", "L",
                                  "C", "V"))
st_strategy = rename(st_strategy, {"Signal": "StSignal", "_to_short": "_st_to_short", "analyze": "st_analyze",
                                   "_long": "_st_long"})
sn_tracker = section(SN, "TRACKER")
st_tracker = drop_and_pick(section(ST, "TRACKER"), keep=("FIVE_MIN_MS", "new_trade", "advance", "exit_on_flip"))
st_tracker = rename(st_tracker, {"new_trade": "st_new_trade", "advance": "st_advance"})
report = section(SN, "REPORT").replace(
    '        bucket = [r for t, r in closed if score_bucket(t["score"]) == label]',
    '        bucket = [r for t, r in closed if t.get("score") and score_bucket(t["score"]) == label]').replace(
    '"<b>Por score</b>"', '"<b>Por score (Sniper)</b>"')
alerts = section(SN, "ALERTS")
alerts = alerts.replace("🎯 <b>SNIPER</b> —", "📡 <b>RADAR BTC</b> • 🎯 Sniper —").replace(
    'f"<b>SNIPER</b> •', 'f"<b>RADAR BTC</b> • Sniper •')
st_methods = methods(section(ST, "ALERTS"), "Notifier", {"header", "info_message", "plan_message", "event_message"})
st_methods = rename(st_methods, {"plan_message": "st_plan_message", "event_message": "st_event_message",
                                 "TITLE": "ST_TITLE"})
st_methods = st_methods.replace("<b>SUPERTREND 200</b> •", "<b>RADAR BTC</b> • ST200 •")
alerts = (alerts.rstrip("\n") + '\n\n    # ------------------------------------------------------------ ST200\n'
          '    ST_TITLE = "📡 <b>RADAR BTC</b> • 📈 ST200"\n\n' + st_methods)
alerts += '''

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
        return "\\n".join(lines)
'''


head, main_body = MAIN.split("# ---- CORPO ----\n", 1)
parts = [head.rstrip("\n"),
         ("EXCHANGES", exchanges), ("SNIPER: ESTRATÉGIA", sn_strategy), ("ST200: ESTRATÉGIA", st_strategy),
         ("SNIPER: ACOMPANHAMENTO", sn_tracker), ("ST200: ACOMPANHAMENTO", st_tracker), ("RELATÓRIO", report),
         ("MENSAGENS", alerts), ("PROGRAMA PRINCIPAL", main_body)]
out = [parts[0]]
for title, body in parts[1:]:
    out.append(f"\n\n# {'=' * 70}\n# {title}\n# {'=' * 70}\n{body.rstrip()}\n")
(RAIZ / "robos/radar_btc.py").write_text("".join(out), encoding="utf-8")
print("robos/radar_btc.py montado")
