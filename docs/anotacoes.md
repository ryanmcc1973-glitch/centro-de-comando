# Anotações para revisar com os relatórios de domingo

Ideias e observações juntadas durante a semana. Nada aqui foi implementado ainda (salvo onde indicado).

## Relatórios semanais 01/11 a 08/11 (simulação dos robôs)
| Robô | Encerradas | Acerto | Resultado |
|---|---|---|---|
| Radar Lista | 258 | 37% | +2,0R (+8,57 USDT) |
| Ásia | 25 | 44% | −1,2R (−15,08 USDT) |
| Profile | 31 | 42% | −3,1R (+5,61 USDT; risco mudou 1→3→5) |
| Sniper | 17 | 29% | −6,3R (−29,41 USDT; mistura 3 versões) |
- Radar por tipo: AGULHA 53, 49%, +14,9R (melhor sinal da semana); RESPIRO 78, 29%, −1,6R; SWEEP 127, 36%,
  −11,2R (o resumo de um dia tinha sugerido o contrário). Filtros novos de RESPIRO/SWEEP só entraram em 07/11.
- Ásia e Profile: SELL LIMIT ganhou, BUY LIMIT perdeu (semana de queda do BTC) → filtro do BTC.
- Ásia: "fechando tudo às 05:00" +3,2R (52%) contra −1,2R segurando — 2ª semana seguida a favor de fechar.
- Score inconsistente: no Ásia 90+ foi o melhor (+3,6R); no Sniper e no Profile, não.
- Ásia executou 27 de 70 (39%).
- Total simulado ≈ −8,6R → recomendação de voltar o risco para 3 USDT até os ajustes provarem.
- Proposta: (1) Ásia encerra tudo no fim da sessão; (2) filtro do BTC no Ásia e no Profile; (3) Sniper pausado ou
  1 USDT sem ordens STOP; (4) risco 3 USDT; (5) Radar como está, AGULHA em destaque.
- Decisão (08/11): (1) e (2) **implementados**; (3) Sniper vai ganhar setup novo (o usuário vai definir);
  (4) risco continua 5 USDT (reduzido para 3 USDT em 10/11 após 6 stops; de volta a 5 USDT em 11/11 por decisão do usuário); (5) Radar como está.

## Relatório semanal 08/11 a 15/11 — Sniper (setup Bruno, 1ª semana; versões mudaram em 11/11 e 13/11)
- 67 sinais, 22 executados (33%), 22 encerrados: acerto 45%, **+8,6R (+42,94 USDT)**, média +0,39R.
- BUY LIMIT 8: 75%, +12,9R • SELL LIMIT 14: 29%, −4,3R (semana de BTC em queda e mercado com medo: os shorts
  em pullback foram espremidos nos repiques).
- Score: 80–89 o melhor (67%, +7,4R); 90+ pior (33%, −0,8R) → de novo o score não ordena o acerto.
- Fórmula 70/70: bloco 1 em 22/70, acerto 45%.
- A observar: se os SELL continuarem negativos, exigir para vendas o 2h/4h também em SHORT (sem venda contra).

## Relatórios 08/11 a 15/11 — Ásia, Radar e Profile
- Ásia: 46 sinais, 18 executados (39%), acerto 44%, +1,4R (+7,00 USDT), +0,08R/op. SELL LIMIT 9: 67%, +4,1R;
  BUY LIMIT 8: 12%, −3,5R; SELL STOP 1: +0,8R. Score 80–89: 80%, +3,2R; 70–79: 33%, −0,8R. (Já fechando às 05:00.)
- Radar: 237 planos, 163 executados, 161 encerrados, acerto 47%, +1,4R (+6,05 USDT) ≈ +0,01R/op.
  AGULHA 56: 34%, −17,4R (semana anterior: +14,9R!) • RESPIRO 53: 55%, +12,0R (recalibrado 10/11) • SWEEP 52:
  52%, +6,8R (semana anterior: −11,2R). Os tipos se invertem de uma semana para outra → sem vantagem estável;
  2 semanas somam ≈ +3,4R em ~420 operações.
- Profile: 20 sinais, 16 executados, 15 encerrados, acerto 47%, +2,0R (+9,82 USDT), +0,13R/op (semana anterior
  −3,1R). SELL LIMIT 14: 50%, +3,0R; BUY LIMIT 1: −1,0R (filtro do BTC barrou as compras). Score 80–89: 57%, +3,2R.
- Comparação por operação: Sniper +0,39R • Profile +0,13R • Ásia +0,08R • Radar ≈ +0,01R. Total simulado ≈ +13,4R.
- Score 80–89 foi a melhor faixa no Sniper, Ásia e Profile nesta semana (70–79 negativo no Ásia e no Profile);
  na semana anterior o padrão era outro. Candidato a filtro (nota mínima 80) se repetir na próxima semana.
- Recomendação: dinheiro real no Sniper; Ásia opcional; Radar só como lista/monitoramento até mostrar vantagem.

## Relatórios 15/11 a 22/11 — Sniper, ST200 e Ásia
- Sniper: 31 encerradas, acerto 48%, +3,9R (+19,51 USDT), +0,13R/op. BUY LIMIT 7: 0%, −6,2R • SELL LIMIT 24: 62%,
  +10,1R (semana 1 foi o contrário: compras 75%). Score: 90+ +2,5R • 80–89 −2,0R • 70–79 +4,0R • <70 −0,6R
  (de novo sem ordem). Duas semanas: ≈ +12,5R em 53 operações (+0,24R/op).
- ST200 (1ª semana, versões com 5m e antecipação): 42 encerradas, acerto 38%, +8,0R (+40,09 USDT). BUY ANTECIPAÇÃO
  15: −2,5R • BUY PULLBACK 6: 0%, −5,8R • SELL ANTECIPAÇÃO 11: +9,7R • SELL PULLBACK 10: +6,7R. FIL (stop de 0,4%) deu
  +10,5R sozinha: sem ela, ≈ −2,5R.
- Padrão comum: compras perderam (Sniper −6,2R; ST200 −8,3R), vendas ganharam — o lado do mercado decide.
  Proposta: filtro de direção (SuperTrend do 4h/diário ou BTC) bloqueando operações contra o mercado no Sniper
  (o ST200 já tem o filtro do tempo maior desde 19/11).
- Ásia: 40 sinais, 17 executados (43%), acerto 71%, **+9,3R (+46,46 USDT)**, +0,55R/op — melhor semana do Ásia
  (semana anterior +0,08R/op). SELL LIMIT 13: 69%, +9,1R; BUY LIMIT 2: +0,7R; BUY STOP 2: −0,5R. Score 80–89 +6,6R,
  70–79 +2,7R. Primeira semana inteira com fechamento às 05:00 + filtro do BTC + stop máx. 8%.
- Por operação: Ásia +0,55R • ST200 +0,19R • Sniper +0,13R. O filtro de direção do Ásia (BTC) reforça a proposta
  de filtro de direção no Sniper.

## Relatório 22/11 a 29/11 — Sniper
- 26 encerradas, acerto **62%** (meta do Bruno), **+20,3R (+101,34 USDT)**, +0,78R/op — melhor semana.
  BUY LIMIT 11: 45%, +2,4R • SELL LIMIT 15: 73%, +17,9R. Score: todas as faixas positivas, sem ordem (abaixo de 70:
  14 ops, +6,1R). Saída antecipada (amostra pequena): saindo +0,5R × segurando +1,9R → segurar rendeu mais.
- Três semanas: ≈ +32,8R em 79 operações (+0,42R/op). Com compras positivas nesta semana, o filtro de direção no
  Sniper fica em espera (continuar medindo).

## Observações dos resultados
- **Ásia — ordens que não executam:** ~30–40% executam (31/10: 5; 01/11: 3; 02/11: 6; 05/11: 2; 06/11: 3 de 10). Entradas longe do preço em boa parte
  das noites. Avaliar pela distância da entrada (as mais perto x as mais longe) e quanto rendem as que executam.
  Só aproximar entradas se os números pedirem — a entrada tem que continuar boa.
- **Ásia — saída às 05:00:** relatório 1 mostrou "fechar às 05:00" (−0,2R) melhor que segurar (−0,6R); depois,
  SUI/FARTCOIN/DOGE bateram TP2 após a sessão. Regra em uso: sem TP1 fecha; com TP1 deixa correr com stop na
  entrada; não executada cancela.
- **Score 90+** foi pior que 80–89 no relatório 1 (amostra pequena). Bônus de liquidez já reduzido e penalidade
  de moeda repetida já implementados (04/11).
- **Sniper (Londres/NY):** 04/11 teve 4 SELL no stop juntos (BTC virou para cima). Já implementado: filtro do BTC,
  máximo 3 no mesmo lado, só compras nas 50 maiores altas (05/11). Avaliar a validade das ordens até 14:00/15:00
  em vez de 17:00 (DOGE executou 16:55 e perdeu).
- **Radar Lista 06/11 (1º resumo de planos):** 33 planos, 31 executados, 17 encerrados, −5,1R. Por tipo:
  RESPIRO 7 stops e 0 acertos (≈−7R); SWEEP 6 TP1→zero e 2 stops (≈+1R); AGULHA 1 zero e 1 stop. Nenhum plano
  chegou ao TP2 (vários bateram TP1 e voltaram). Avaliar: tirar RESPIRO dos planos (ou filtrar com o SuperTrend do
  4H a favor / regime), TP2 mais curto ou saída maior no TP1, e menos planos por dia (quase todos executam porque a
  entrada é no fechamento). Até lá: priorizar SWEEP, evitar RESPIRO. **10/11: RESPIRO recalibrado** (limitada no próximo nível 0,5/0,618, stop além do 0,786 e ≥ 1 ATR) e planos recalculados quando o preço já passou da entrada (caso HYPE).
- **Erros de execução que custaram:** alavancagem esquecida (IRYS 20x, INJ 100x — liquidações), ordens do Ásia não
  canceladas que executaram fora da sessão (TRX, talvez UNI), parcial do TP1 não realizada (WLD).
  08/11: ACT long 20x liquidada (−10,79 USDT, −100% da margem; entrada 0,01105, liquidação 0,010548 = −4,5%):
  com risco de 5 USDT o stop ficaria ~2,3% abaixo e deveria ter saído antes — provável stop não colocado/não
  acionado. ARB long 17x no stop dentro do plano (−4,85 USDT). MET long 13x (Sniper antigo, aberta 06:59, mantida
  após o fim da sessão das 17:00) no stop às 18:55: −5,72 USDT (stop 0,2984, saiu a 0,2975 = derrapagem + taxas).
  Dia 08/11 nas operações reais: −21,36 USDT. Regra do Bruno após stop: reduzir a próxima operação.
  09/11: PEPE long 18x do Sniper novo (Bruno): entrada 0,00000509, SL 0,00000499 (−5), alvo 0,00000531 batido
  às 12:46: **+10,93 USDT** (2,2R). Stop subido para a entrada+ depois do avanço. 1º acerto do setup novo.
  10/11: CAP short 6x no stop (entrada 0,1116, saída 0,11938, stop ~7%): −4,78 USDT, dentro do plano. OP long 20x
  saiu no zero a zero (+0,14). Ordens ENA e PUMP de 09/11 (vencidas) mandadas cancelar. ONDO long 20x (Radar) no stop: −2,93 USDT (plano −2,86). XRP short 20x no stop às ~15:50: −2,81. HYPE short 20x (Radar RESPIRO, entrada 72,2 em vez da limitada 71,86 do plano; stop 72,44 ficou a 0,33%) às 17:50: −1,32. Real desde 08/11: −22,13 USDT (1 alvo, 1 zero a zero, 7 stops).
  11/11: PEPE long 20x (Radar SWEEP), 30M PEPE, entrada 0,0000050420, saída 0,0000049913 (antes do stop do plano 0,0000049494): −1,60. Real desde 08/11: −23,73 USDT (1 alvo, 1 zero a zero, 8 stops).
  14/11: XPL short 18x (Sniper com stop novo acima do topo do rompimento): entrada 0,0502, saída 0,04827 antes do
  alvo 0,04774: **+8,24 USDT** (~1,6R). PUMP short 13/11 saiu no zero (−0,11). USELESS long **30x LIQUIDADA**
  (500 moedas, entrada 0,12836, liquidação 0,12536 = −2,3%; perda ≈ margem ~2,1 USDT): alavancagem acima da
  sugerida e sem stop antes da liquidação — mesmo erro da ACT, só não doeu mais porque a posição era pequena.
  Real desde 08/11 (operações mostradas): ≈ −17,7 USDT.

## Ideias para decidir
1. **Regime do diário** (lateral x tendência) em cada alerta do Radar e no relatório. Diário lateral favorece
   "ida e volta" na faixa (SWEEP, extremos); tendência favorece SUPERTREND/pullback. Inspiração: grupo do Daniel
   Felice (BTC diário de lado entre ~69k e ~83–92k, várias operações no 30m).
2. **Kairi** (distância % entre preço e média de 25; limites = metade da volatilidade do ativo) como sinal de
   retorno à média no Radar, com vela de virada e filtro de tendência do 4H.
3. **Fibonacci "filé mignon"** (máxima → mínima do dia, operar de 76,4% a 23,6%): faltam regras de topo/fundo
   confirmado e stop. Perfil "P" virou o robô Profile.
4. **Gestão de saída única** (o usuário não gosta de parcial): opção de um alvo só + stop móvel (sobe o stop
   conforme o preço anda), com relatório medindo esse estilo. Exemplo no grupo (06/11): compra no BTC ~75,3k após o
   Buy no fundo do recuo, TP fixo e stop móvel subindo até fechar no lucro.
5. **Lista negra por moeda** (IRYS, HYPE citadas): decidir com o "resultado por moeda" do relatório (já
   implementado), não por uma ou duas perdas.
6. **Sobreposição Ásia × Sniper:** opção A (Sniper na Wispbyte lendo o state.json do Ásia) adiada; por ora a rotina
   das 04:45 resolve.
7. **Filtro do BTC no Ásia e no Profile** — implementado em 08/11.
8. **Lembrete de alavancagem** nos alertas ("confira a alavancagem do par antes de enviar") — oferecido, não pedido.
9. **Backtest com dados reais:** liberar no ambiente o acesso aos dados públicos da OKX/MEXC para testar variações
   (SuperTrend, distância das entradas, regime) no histórico.
10. **Calendário macro/geopolítico:** avisar nos planos os dias de CPI, NFP e decisão do Fed (10:30 ou 16:00 de
    Brasília) e evitar ordens/posições perto do horário (Sniper é o mais exposto). Fonte: agenda econômica
    automática (precisa de acesso a dados) ou lista manual de datas no topo do código. Inspiração: post da
    cripto.ico ("quem opera futuros e não olha o macro e o geo vira doador de liquidez").
11. **Fim de semana:** volume costuma ser fraco (preço lateral, menos execução, mais stops por ruído). Avaliar
    reduzir risco/quantidade de ordens no sábado e domingo e separar no relatório o resultado dias úteis × fim de
    semana. Exemplo: BTC 06/11 caiu de 80k para ~75k e começou a andar de lado com volume secando.
12. **Volume mínimo do universo:** Radar exige 30M USDT/24h e Profile 5M; moedas menores (ex.: ACT 06/11, +13% no
    4h, só 2,8M de volume no spot da Binance) ficam de fora de propósito (manipulação, pavios). Avaliar se vale
    baixar o mínimo, sabendo que o risco sobe.
13. **Forex** (depois do cripto estar redondo): conta demo na Pepperstone, estratégia Ásia → Londres em GBP/USD e
    EUR/USD.

## Áudio do Daniel Felice (06/11) — ajustes possíveis no setup SUPERTREND do Radar
- Rompimento forte de uma **resistência** (BTC 78–79k) — hoje o gatilho é só cruzar as SMA 8/21; exigir também
  fechar acima de um topo anterior.
- Pullback: comparar o volume da volta abaixo do nível rompido com o volume do rompimento (menor = correção,
  maior = virada). Já existe "volume do recuo <= 0,7× o do impulso".
- Correção típica 0,5–0,618, às vezes ~70%: estender a zona de ouro até 0,705.
- Na zona, ele espera o preço "pedir volta" no 15m (confirmação). O usuário prefere entrar no fim do pullback,
  antes da retomada — testar as duas formas.
- Print do histórico do BTC: impulso ~55k → ~110k corrigiu até ~76k (~0,6, zona de ouro), apareceu Buy do
  SuperTrend logo após o fundo e retomou até ~125k. Terceira opção de entrada para testar: virada do SuperTrend
  (1-2-10) depois do pullback na zona de ouro, como confirmação do fim do recuo.
- A linha do SuperTrend do 30m contra a operação funciona como resistência (BTC 06/11: preço encostando em
  76.517 após a queda; "se não romper forte a trend vai ter mais queda"). Incluir essa linha no cálculo do espaço
  até a resistência (hoje só pivôs do 4H/diário) e só entrar quando o preço romper com força.
- Saída na resistência histórica (já é o TP2). Operar no 1h para pegar movimentos de ~2h: testar o setup também
  no 1h. Viés pelo diário ("amarela do diário").

## Bruno Aguiar (MAC Treinamento, aula 02) — base do novo Sniper (em definição)
- Regras: (1) só entrar depois de um rompimento (ex.: fechar além da SMA "amarela"); (2) confirmar com volume
  e estrutura (não entrar com volume de agressão caindo nem no meio de movimento esticado); (3) calcular alvo
  (espaço até o próximo suporte/resistência, ex.: SMA200) e stop técnico antes de entrar; (4) só sair num
  rompimento no sentido contrário; (5) entrar no sentido do novo rompimento (virar a mão); (6) nunca sair do setup.
- Gestão dele: até 20% da banca por operação, stop gain 200% / stop loss 80% da margem (≈ 2,5 : 1), meta de 60% de
  acerto; após um stop, a próxima entra com ~5% da banca. "Fórmula 70/70": blocos de 70 operações pequenas.
- Pontos de atenção: 20% da banca × 80% de perda = 16% da banca por stop (5 stops seguidos levam ~58% da banca);
  os 60% de acerto não aparecem nos nossos relatórios (melhor tipo: AGULHA 49%). Manter risco fixo em USDT.
- A definir: período e tempo gráfico da SMA "amarela"; o que conta como rompimento (fechamento + volume mínimo);
  entrada a mercado no fechamento ou limitada no reteste; stop (abaixo da vela do rompimento ou do último fundo);
  se o usuário consegue executar alertas ao vivo entre 05:00 e 17:00. Parecido com o SUPERTREND do Radar.
- Respostas do usuário (08/11): amarela = SMA 21; linha azul = média de 20 do volume; confirmação na vela
  seguinte também com volume; Fibonacci do fundo do rompimento ao topo, zona 0,5–0,618; volume do pullback secando.
  Setup é um só em todos os tempos: rompimento e gatilho no 30m, com longs e shorts do 30m "dentro" das ondas
  do 2h/4h (não basta "SuperTrend a favor"). D = contexto. Operar os dois lados ("ganhar nos dois movimentos").
  Entrada: ordem limitada entre 0,5 e 0,618 conforme o volume, sem esperar vela de virada. Stop conforme a
  entrada, risco de 5 USDT (antes tinha dito 3). Alvo: topo/fundo do 2h, com aviso de saída no rompimento
  contrário. 24h. Moedas: evitar só as muito voláteis/manipuláveis.
- **Implementado em 08/11** (`robo_sniper/`, estado em `state_sniper_bruno.json`): gatilho no 30m, ordem
  limitada no 0,5/0,618, stop além do 0,786, alvo no topo/fundo do 2h (mín. 1,5R), saída no rompimento
  contrário, fases do 2h/4h (D contexto), 24h, risco 5 USDT, blocos de 70 no relatório. O Sniper da faixa da
  Ásia foi para `robo_sniper_londres/`. A conferir nas primeiras semanas: quantidade de sinais, acerto por
  bloco, se o 0,5 executa pouco e se o alvo no 2h está longe demais.
- **Em aberto (11/11): stop do Sniper.** USELESS long: stop além do 0,786 (0,136421) foi varrido e o preço voltou;
  o fundo do rompimento (0,1348) segurou. Proposta: stop abaixo do fundo do rompimento (0% da Fibo) − 0,2 ATR,
  posição menor para manter o risco em USDT; efeito: R:R menor e menos alertas. Decidir se mantém o mínimo de
  1,5R ou baixa para 1,2R. **Decidido e implementado (11/11):** stop abaixo do fundo do rompimento − 0,2 ATR e alvo = primeiro nível que paga ≥ 1,5R (topos do 2h, do 4h, extensões 1,272/1,618).
  13/11: PUMP short contra a recuperação do 30m → filtro de volume do pullback mais rigoroso (todas as velas abaixo da linha azul; maior vela < 50% da maior do impulso). Ideia para o relatório: separar operações a favor × contra a tendência do 30m.
  16/11: WLD long seguindo o alerta à risca (BUY LIMIT 0,2593 na MEXC) executou, mas o robô (preço da OKX)
  marcou "não executou" → folga de 0,15% para contar a execução e aviso "se a sua já executou, siga com o stop e
  o alvo do alerta". WLD fechada a 0,2631: +3,91 USDT. BNB short 20x aberto (stop 600,22, alvo 565,6).
  16/11: BNB (+1,02) e HYPE (+3,78) fechadas seguindo o aviso "rompimento contrário" do Sniper (11:30). Lição da
  MEXC: mudar quantidade/margem depois de preencher TP/SL apaga o SL (provável causa da liquidação da ACT).
  Real desde 08/11 (operações mostradas): ≈ −9,0 USDT.
  Às 13:03 o mercado despencou: ~12 vendas do Radar no TP1 (algumas no TP2) e a saída antecipada do Sniper (11:30)
  tirou HYPE/BNB antes da queda → relatório do Sniper passa a medir a saída antecipada (salvou × tirou cedo).
  16-17/11: UNI short (Sniper) no stop −5,00 e AAVE short (Radar SWEEP, ordem de 17:04 executada às 21:12, fora da
  validade de 2h) no stop −5,07 — as duas vendas caíram juntas no repique (correlação). LINK não executou por falta
  de margem. Real desde 08/11 (operações mostradas): ≈ −19,1 USDT.
  17/11: LINK short (Sniper) executou depois e fechou no 0x0 (stop na entrada). OP e QNT short (Sniper) abertas
  conforme o alerta. VVV long: ordem digitada errada (21,934 em vez de 21,2934, gatilho ">=") — refeita, entrou a 21,43 (risco 6,17).
  QNT short fechada a 152,06: **+5,46** • OP short fechada a 0,07471: **+7,41** (as duas do Sniper, seguindo o alerta).
  VVV long no stop às 12:48 (saída 20,858; stop 20,874): −6,54 — maior que 5 pela entrada a 21,43 em vez de 21,2934
  (+ derrapagem/taxas). Mesma queda do mercado que deu lucro nas vendas QNT/OP. Dia 17/11: +6,33 líquido.
  Real desde 08/11 (operações mostradas): ≈ −12,7 USDT.
  18/11: AAVE short 20x (Sniper, entrada 112,56, stop subido para a entrada) fechada na mão às 12:51 com +78,7% da
  margem (~+9,5 USDT). AXIS long 18x (ST200, antecipação) em aberto. ETH long 18x (era a 3ª posição; aberta 11:10, entrada 1.789,3)
  no stop a 1.748: −5,41. AXIS (ST200) saiu no zero a zero às 10:58 (−0,11; stop subido para a entrada).
  ASTER short 7x (Sniper 17/11 15:00, SELL LIMIT 0,5656, stop 0,6016, alvo 0,48) entrou a 0,5657; 19/11 com stop
  na entrada e +5,4 em aberto. Real desde 08/11 (operações mostradas): ≈ −8,7 USDT.
  19/11: ASTER fechada na mão às 12:07 com +61,5% da margem (~+7,0 USDT). HUMA short 9x: card "Closed PNL" +34,2%, mas
  o usuário diz que ainda não fechou (a confirmar). HYPE long 18x (entrada 68,738) saiu no zero a zero às 12:15
  (−0,16; stop na entrada). ONDO long 18x: ordem esquecida (vencida) executou a 0,3013 e deu stop a 0,2976:
  −4,70 (dentro do risco, mas fora do plano). Real desde 08/11 (operações mostradas, sem a HUMA): ≈ −6,6 USDT.
  20/11: LINK short 20x (entrada 8,805, saída 8,56): **+8,62 USDT** (+53,6% da margem). Real desde 08/11: ≈ +2,0 USDT
  — placar real positivo pela primeira vez.
  03/12 (print): ZEC short 80x (setup Bruno, operado na mão): entrada 775,15, saída 726,03 (−6,3%): **+65 USDT**
  (+485% da margem → margem ≈ 13,4 USDT). Real desde 08/11 (operações mostradas): ≈ +67 USDT. A BTC long 100x
  (sem stop, alvo +6000%) não foi registrada (resultado não informado).
  03/12: CT long 18x (Sniper 07:30 UTC, nota 100, BUY LIMIT 0,13813, stop 0,135077, alvo topo do 2h 0,15261 = 4,7R)
  entrou a 0,13811 e saiu a 0,13497 no stop (derrapagem + taxas): **−5,13 USDT**, dentro do plano. 2h estava abaixo
  da zona (0,618–0,786). Real desde 08/11: ≈ +61,9 USDT.
  03/12: SUI long 7x (15:17→18:32, entrada 0,6245, saída 0,6556): **+4,39 USDT** (+34,9%). BTC long 100x (17:58→18:27,
  entrada 52.515,5, saída 53.939,4): **+53,56 USDT** (+266,4%). BTC long 50x (17:57:54→17:58:10, aberta e fechada
  antes da 100x): −0,06. DOT long 50x (16:41→17:42, entrada 0,6276, saída 0,6394): **+8,81 USDT** (+88,5%). DIA long
  20x (fechada antes das 17:42; entrada 0,1091, saída 0,1107): **+2,82 USDT** (+27,4%). Real desde 08/11: ≈ +131,4 USDT
  (03/12 sozinho ≈ +129,4). Pendentes: BTC long +279,65% (valor em USDT), BTC 100x antigo interrompido, HBAR short.
  BTC em ~52–54k em 03/12 (cenário de Elliott do usuário: 44k; invalidação acima de 126k).
  BTC 17/11 17h30: rompimento + pullback raso (~0,382) + retomada sem alerta do Sniper (prováveis: recuo não chegou
  ao 0,5; volume da confirmação abaixo da linha azul inflada pela vela das 12h; nota baixa contra 4h/D em venda).
  → Sniper escreve no console "Diagnóstico BTC/ETH: motivo". Domingo: avaliar entrada no 0,382 se houver vários casos.

## Material do grupo (15/11) — "O método e a visão do BTC no diário" (PDF)
- 6 indicadores em ordem: volume, SMA 8 (branca), SMA 21 (amarela), Pivot SuperTrend 1-2-10, topo/fundo
  (4h ou diário), Fibonacci (0,5 / 0,618 / 0,786); SMA 200 no gráfico. Nada de SMA 50, cunha, retest.
- Entrada: rompeu (SMA 21 ou a trend) com volume → espera o pullback → volume do pullback MENOR que o do
  rompimento → entra "bem no finalzinho do pullback". O pullback pode ir buscar a trend contrária sem invalidar.
- Fim do pullback no 5m: a SMA 8 dobra, rompe a SMA 21 do 5m, faz um mini-pullback sem volume e entra.
- Fractal: 5m → 30m → 2h → 4h → diário; "long, short, long, short".
- BTC diário: Fibo do topo 87.434,7 ao fundo 61.753; 0,786 = 81.938,8 decide (acima: 92k e 109k; abaixo: segue
  caindo). SuperTrend diário em venda (79.876). Preço ~65k em 15/11.
- Ideias para os robôs: (1) linha de contexto do BTC diário (zona Fibo e SuperTrend do D) nos alertas;
  (2) Sniper: aviso de "fim do pullback" pelo 5m quando o preço chega à zona; (3) rompimento também pela
  SuperTrend, não só pela SMA 21.

## Dica do Daniel (17/11) — "movimento de trend a trend" (BTC 1m, prints + áudios 11–14; 10 áudios sem transcrição)
- Prints: BTC 1m 17/11 com Pivot SuperTrend 1-2-10 e SMA 200: na lateral das 13h às 18h, Sell/Buy alternados
  (~15 viradas); o preço vai de uma linha da trend à outra.
- Áudio 12: rompeu a trend (às vezes passa um pouco) → pullbackzinho até 0,618–0,786 da perna que rompeu → a
  SMA 8 (branca) dobra → o preço vai buscar a trend que nasceu do outro lado. No 4h em alta: escada (rompe,
  0,618/0,786, sobe). Short é o espelho, com perna maior para baixo.
- Áudio 13: tocou a SMA 200 por baixo → não comprar; quando a branca virar para baixo, o preço vai buscar a trend
  de baixo (5m); depois nasce uma trend acima da 200.
- Diferenças para o Sniper: gatilho = virada da SuperTrend (não a SMA 21); zona 0,618–0,786 (não 0,5–0,618);
  entrada na virada da SMA 8 (confirmação, não ordem limitada); alvo = linha da trend oposta (alvo curto).
- 90% de acerto: não comprovado; nos prints da lateral parece limpo, mas é visto depois do fato. Medir antes
  (simulação, como o Sniper), começando por BTC/ETH no 5m e no 30m.
- Transcrição completa (15 áudios, 18/11) — o "movimento trend + 200" (long; short é o espelho):
  0) Contexto no tempo maior: preço numa Fibo-chave do D/4h (BTC parou na 0,786 do diário); os gráficos pequenos
     começam a virar.
  1) Abaixo da SMA 200 que cai: rompe a ST para cima, volta a buscar a ST de baixo, rompe de novo ("tuf, tuf"),
     de lado, sem perder o fundo — fundos subindo; as linhas da ST (de venda em cima e de compra embaixo) vão
     subindo em direção à 200. Operações pequenas trend→trend com Fibo 0,618–0,786.
  2) Compressão: a "cabecinha" da ST de venda chega perto da 200 → "entre long, espera" (mesmo indo e voltando).
  3) Explosão: quando a 200 dobra, o preço cruza a 200 com spread ("lapada").
  4) Depois: espera o pullback (pode furar a 200 um pouco, a ST de compra está perto); não perde a 200, rompe a
     ST e busca a que nasceu acima — com as STs acima da 200, fica na operação mesmo nos pullbacks.
  Primeiro toque na 200 por baixo (SMAs 8/21 esticadas) = volta para a ST de baixo; não comprar ali.
  Até onde vai: Fibonacci do tempo maior. Promessas de 300%/3.000% são ROE alavancado, não acerto.
- **Implementado em 18/11 como robô SuperTrend 200** (`robo_st200/`), no lugar do Profile (mesmo bot): BTC, ETH, SOL,
  XRP, BNB no 30m e 5m; avisos de compressão/explosão; entradas na antecipação (encostou) e no pullback, com stop,
  alvo, alavancagem e margem; saída quando perde a 200 com a trend contra. Relatório separa antecipação × pullback.
  18/11: passa a varrer como o Sniper (OKX + MEXC, volume ≥ 10M; 5m só nas 50 maiores); avisos de etapa só para WATCH.
  19/11: FIL 5m com stop de 0,40% pedia margem de 62 USDT a 20x → ST200 só em 15m/30m/1h/2h/4h/6h (sem 5m), stop
  mínimo de 1 ATR; teto de alavancagem 125x no ST200 e no Sniper (a regra liquidação ≥ 2× o stop continua).
  19/11: muitos stops no ST200 (versão 5m/antecipação) → antecipação vira só aviso; entradas só no pullback
  depois da explosão, com filtro da SuperTrend do tempo maior (4h para 15m/30m/1h; diário para 2h/4h/6h).
  Resumo ST200 19/11 (versões antigas, com 5m e antecipação): 20 operações, 17 encerradas: alvo 3, stop 7, saída 7.
  Antecipação 10: alvo 2, stop 4, saída 4 • Pullback 7: alvo 1, stop 3, saída 3. Os 3 alvos foram no 5m; no 15m/30m:
  0 alvo, 4 stops, 3 saídas. R das saídas só no relatório de domingo.
  Sniper 19/11: bloco 1 em 44/70, acerto 41%, +3,4R (era +5,0R em 31/70; as últimas 13 deram −1,6R, quase todas vendas).

## Dica do grupo (26/11) — "por que o Bruno tem 100% de assertividade"
- Print: BTC 30m com SuperTrend, SMA 8/21/200. Subida forte (~56k → ~62,5k, linha amarela desenhada), Sell da
  trend no topo, queda, Buy no fundo (~58k), nova subida; linha vermelha desenhada projetando um recuo até ~59,3k e
  depois subida forte (acima de 63k).
- Texto: "Depois de uma subida forte, espera o rompimento da SMA amarela com volume ou a trend." "Depois do
  primeiro pullback vc ..." (mensagem cortada no print — pedir o resto).
- Leitura provisória: depois de um impulso forte, a primeira quebra da SMA 21 (com volume) ou da SuperTrend marca o
  pullback; a entrada é no fim do PRIMEIRO pullback, a favor do impulso. É o gatilho do Sniper; a novidade seria
  priorizar o primeiro pullback depois de um impulso forte (e aceitar a quebra da trend como alternativa à SMA 21).
  "100% de assertividade" = afirmação do grupo, não medida.

## Radar BTC (01/12)
- Radar Lista substituído pelo **Radar BTC**: só BTC e SOL, no 30m, mesmo bot e servidor (SillyDev, app.py).
- Duas lógicas independentes: 🎯 Sniper (SMA 21 + zona de ouro) e 📈 ST200 (SuperTrend × SMA 200, entrada no pullback
  com a SuperTrend do 4h a favor). ⭐ Confluência quando os dois apontam o mesmo lado; aviso quando o outro já tem
  operação aberta na moeda. Relatório separa "(Sniper)" × "(ST200)"; 70/70 conta só o Sniper.
- Sniper e ST200 completos continuam rodando como estão.
- Mesmo dia: cada alerta conferido pela outra lógica. Sniper: compra só acima da SMA 200 do 30m (ou com o ST200 de
  compra ativo) e SuperTrend do 4h a favor. ST200: 4h a favor + regra de volume do Sniper no pullback + alvo do
  Sniper (topo do 2h/4h ou extensão que pague 1,5R). ⭐⭐⭐ confluência • ⭐⭐ filtros ok • barrados são simulados sem
  enviar; o relatório compara os três grupos para decidir com números se os filtros ajudam.
- Instalado no SillyDev (app.py) em 01/12 às 10:37 — "RADAR BTC online" confirmado no Telegram.

## Robô ST Large Spread (03/12) — ex-ST200, movimentos longos (nome dado pelo usuário; no começo era "Caçador")
- Origem: ZEC short 80x (setup Bruno) +65 USDT (~13R): leitura no 2h, entrada depois do pullback, alvo no diário
  ($605; saiu antes em 726). "Spread" = espaço livre entre a entrada e o alvo.
- Decisões do usuário: transformar o ST200 (mesmo bot, o antigo do Profile); entrada igual à do Sniper, só que no
  2h (limitada na zona 0,5/0,618, stop além do fundo/topo do rompimento, risco 5 USDT); alvo = linha da Pivot
  SuperTrend do D; filtro de espaço ≥ 4R e ≥ 8%; saída única, stop na entrada em 1,5R e depois na SuperTrend do 2h;
  aviso de saída se o 2h romper a SMA 21 contra com volume; OKX + MEXC com volume ≥ 10M; alavancagem até 125x.
- Consequência da regra: a linha do D só fica à frente do preço quando a operação vai contra a tendência do
  diário (vender esticado acima da linha de compra, comprar esticado abaixo da de venda) — conferir se é isso.
- Relatório: "Alvo x movimento" (quanto o preço andou a favor, em R, contra o alvo) para calibrar o alvo do D.
- Mesmo dia (usuário: "volume é um dos mais importantes indicativos"): também alerta A FAVOR do D, sem alvo fixo
  (o próximo topo/fundo do D só como referência). Nos dois tipos, volume a favor em pelo menos 3 de 4 tempos
  (30m, 2h, 4h, D; o D obrigatório), comparando o volume das últimas 10 velas a favor × contra. Saída por volume:
  volume contra no 30m e no 2h ao mesmo tempo (vale depois de 1,5R ou de passar do topo do impulso). Relatório
  separa "(a favor do D)" × "(contra o D)" e mostra quanto as a favor andaram e quanto a saída capturou.
- Instalado na Wispbyte (robo_st200.py, ao lado do Ásia) em 03/12 — "ROBÔ ST LARGE SPREAD online" confirmado.
- ST200 original guardado em `robos/arquivo/robo_st200_v1.py` (o Radar BTC continua usando ele). Sem backtest:
  o ambiente não acessa a OKX.

## Cópia dos alertas no Gmail (03/12) — ideia do Claude Duet
- O Duet lê o Gmail, não o Telegram. Todos os robôs (Ásia, Sniper, ST Large Spread, Radar BTC) mandam cada mensagem
  também por e-mail, com assunto "[Robôs] <robô>: <1ª linha>". Senha de app do Google digitada pelo usuário no
  topo de cada arquivo (não passa pelo chat nem pelo GitHub). Risco: hospedagem grátis bloquear SMTP (465/587);
  plano B seria uma API de e-mail por HTTPS.
- 03/12 à noite: os 4 robôs instalados com a senha de app; os 4 e-mails "online" chegaram no Gmail (SMTP liberado
  na SillyDev e na Wispbyte).

## Queda do BTC 03–04/12 e regras de volume novas (04/12)
- BTC caiu de ~59,6k (02/12) para 47.456 (mínima OKX em 04/12), com 3 pullbacks no 4h; nenhum robô alertou.
  Usuário: "Teve 3 pullbacks!!" e "pelo menos 2 dos 3 tiveram volume". Previsão dele por Elliott: 44k.
- Replay vela a vela com as velas reais da OKX (o ambiente agora acessa www.okx.com e contract.mexc.com):
  1) o rompimento da SMA 21 "não valia": a vela do cruzamento e a seguinte tinham volume abaixo da média
     (30m: 0,88×; 2h: confirmação 0,64×); o volume forte só veio 2 a 5 velas depois (2,6× a 6,3×);
  2) os pullbacks tiveram volume mesmo (2h: 2,6× e 2,1× a média do impulso) e o setup clássico os descartava;
  3) o 3º pullback (04/12, 50,1k → 52,3k) foi só 16% da queda inteira: para o robô ainda era impulso.
- Decisão do usuário: aplicar no **Radar BTC** e no **ST Large Spread**; o **Sniper fica como está** (setup do Bruno).
- Regras novas (`ferramentas/regras_volume.py`): o rompimento vale se o volume aparecer até 3 velas depois do
  cruzamento (as duas primeiras fechando além da SMA 21, sem voltar antes do volume); a média de volume do recuo
  pode passar de 70% da do impulso. Continuam as travas por vela no pullback (última vela abaixo da linha azul,
  nenhuma vela na linha azul, maior vela < metade da maior do impulso). Alerta marcado "🆕 Regra nova (04/12)";
  relatório de domingo compara "Regras novas" × "Setup clássico".
- Teste no Radar BTC (01/11 a 04/12, OKX): BTC −3,0R → −1,4R (pegaria o SHORT de 03/12 17h30: entrada 53.541,
  stop 55.233, alvo 50.810 atingido, +1,6R); SOL +0,57R → +0,51R. Soltar também as travas por vela foi testado e
  piorou (SOL −4,9R, o dobro de sinais) — descartado.
- No ST Large Spread (2h), mesmo com as regras novas, essa queda não daria alerta: em 02/12 o D não tinha volume a
  favor (3/4 sem o D) e as velas dos pullbacks tiveram 2,2× a 2,8× a linha azul. As regras valem para os próximos.

## Dicas do Daniel (05/12, 05:07–05:52) — 9 prints do grupo "Informações de investimento"
Contexto: segundo o usuário, o Daniel fez ~1000% por dia em 03 e 04/12 (BTC e ZEC) "só aproveitando os pullbacks",
e ~500% em 05/12 a partir das 5h. Os indicadores dele: SMA branca (curta) e amarela (21), linha roxa = SMA 200,
SuperTrend em degraus (vermelha/verde, com Buy/Sell) e volume com média azul.
- **BTC 30m (05:08):** "Modo Grécia na direção da pressão. Espera o primeiro topo e shorta." Depois da cascata
  até ~41,7k (pavio, volume gigante), ele vendeu o 1º repique em **45.300**, onde o preço encostou na SMA amarela,
  com a SuperTrend vermelha acima (46,8k). É o pullback depois da cascata que os nossos robôs não pegavam.
- **ZEC 30m (05:24):** venda em ~935–940 (topo do repique, embaixo da SuperTrend vermelha), alvo 802,28; suporte do
  D em 650,60. "Pode ser o ativo que for: se pegar a operação no momento certo e colocar o **stop no indicador
  certo**, lucra e muito. Pega firme nos estudos desses indicadores."
- **ZEC 4h (05:28):** o repique bateu na **SMA 200 do 4h** (~942) e voltou. "Não é que ela não respeita os
  indicadores: você tem que **calcular a força do ativo** naquele momento" (não passou a 200 do 4h = fraca).
- **ZEC D (05:30–05:33):** a SuperTrend vermelha do D (1.010) é resistência "mais forte ainda". "Na ZEC longo prazo
  é queda e mais queda." Quem pensa em ZEC voltar a 2.000: "esquece, não vai acontecer".
- **ZEC semanal (05:36):** "Cruzamento acontecendo no semanal" — SMA branca cruzando para baixo da amarela; seta
  até abaixo do suporte do D (650).
- **BTC 30m (05:47) — regra de fundo:** fundo em **41.695,8**. "Os pullbacks que forem acontecendo não podem passar
  esse fundo — **no fechamento de preço**. Se isso acontecer, é considerado o fundo do BTC. Muito provável que é,
  porque chegou nos limites de Fibo dos maiores gráficos."
- **BTC mensal (05:50):** Fibo de 14.913 (1) a 126.107 (0): 0,236 = 99.866 • 0,382 = 83.631 • 0,5 = 70.510 •
  0,618 = 57.390 • **0,786 = 38.709**; LTA mensal desde 2022 passando por ~42–45k. "Posso cravar que esse foi o
  fundo. Só que pela minha experiência vocês **só compram nos pullbacks**."
- Elliott do usuário (alvo 44k em 04/12): o BTC passou dos 44k e fez fundo em ~41,7k.

**O que dá para levar para os robôs (a decidir com o usuário):**
1. Venda no 1º repique depois da cascata, na SMA 21 do 30m, com a SuperTrend contra (é o caso da queda de
   03–04/12). Simular em silêncio no Radar BTC e medir no relatório antes de ligar.
2. "Força do ativo": repique que não fecha acima da SMA 200 do 4h = fraco → filtro/nota a favor da venda (e o
   contrário na compra). O ST Large Spread já usa a SuperTrend do D como alvo/resistência.
3. Stop "no indicador certo" = além da linha da SuperTrend (o ST200/Radar já usa; o Sniper usa o fundo do rompimento).
4. Fundo confirmado: depois de um fundo com volume extremo, compras só em pullbacks que fecham acima do fundo
   (fundos mais altos); fechamento abaixo invalida.
5. Semanal com a SMA curta cruzando a 21 = viés de longo prazo (contexto para o Large Spread a favor/contra o D).

## Dicas do Daniel (05/12, 07:29–08:14) — 10 prints: o short de +725% e a saída no suporte
- **Trade:** BTC short 150x (BingX), entrada **44.719,6**, saída **42.558,1** às 07:33 = −4,8% no preço ×150 =
  **+725%** (às 07:29 estava +331%). A entrada é a linha "Venda" do gráfico de 30m, no repique até a SMA amarela,
  com a SuperTrend vermelha acima (46.650). Com 150x a liquidação fica ~0,6% acima da entrada: o stop dele tem que
  ser bem curto (perto do topo do repique).
- **Saída antes do suporte:** "Já saiu? — Sim, pra que vou ficar se estou com esse lucro. **Aqui tem meta.**"
  "**Nunca fica em operação assim: o preço desce forte e pode voltar forte. Bateu ali eu saio. É um suporte.**"
  (O suporte é o fundo de 41.695,8.) Minutos depois o BTC voltou a 44,7k — a saída estava certa.
- **"Olha o volume" (07:38):** vela verde de volume enorme no pavio de baixo do 30m = compradores entrando.
- **ZEC (08:10) "Olha o indicador de long aí":** de novo uma barra de volume verde gigante no fundo do 30m/4h.
  Volume de clímax comprador no fundo = sinal para sair do short / pensar em compra.
- **Leitura da ZEC (08:12–08:14):** no D, Fibo de 1.702,09 (1) até ~651 (0): 0,236 = 904 • 0,382 = 1.057 •
  0,5 = 1.180 • 0,618 = 1.303 • 0,786 = 1.479. Ele projeta um repique até a região de 0,5–0,618 (1.180–1.303);
  no semanal, depois disso, uma queda forte (para a região de 200–300) e só então a alta acima de 2.000.
- **"Modo Grécia":** o modo dele no dia a dia, na direção da pressão do momento. "No modo Grécia [a leitura de longo
  prazo] não quer dizer nada, tanto faz. Não estou nem aí pra onde ela vai. **Não foco mais no longo prazo.**"
- **Estilo de vida (o mesmo objetivo dos robôs):** "Não quero ficar na tela. **É calcular o SL e o TP e ter
  liberdade.** Vou chegar no nível do Bruno. Não quero ser trader. Alguns dias, 6 horas de tela tudo bem; direto não."
- Áudios de 1:45 e 0:17 (07:29–07:30) não puderam ser ouvidos: se o usuário transcrever, entram aqui.

**Para o estudo do setup (a decidir):** (1) alvo/saída no suporte mais próximo (fundo anterior), não deixar correr;
(2) barra de volume gigante a favor do lado contrário no fundo/topo = sair (o "indicador de long/short");
(3) meta diária; (4) alavancagem alta só com stop muito curto no topo do repique.

## Aviso de volume de clímax contra (05/12) — nos 4 robôs, só aviso
- Pedido do usuário (a partir das dicas do Daniel): encaixar o "volume de clímax do lado contrário" nos robôs, como
  aviso de saída, inclusive no Sniper e no Ásia (no Sniper só mensagem: placar e 70/70 não mudam).
- Regra: operação executada e no lucro; vela com volume ≥ 2,5× a média de 20 que faz o fundo (vendido) / topo
  (comprado) das últimas 20 velas e fecha na metade do lado contrário. Um aviso por operação. 2h no Sniper, ST Large
  Spread e Radar BTC; 1h no Ásia. Relatório semanal: "saindo no aviso" × "gestão do robô".
- Estudo OKX, 20 maiores contratos, ~25–50 dias, 8 velas depois (em queda; altas espelhadas):
  | tempo | fundo novo com clímax 2,5× | sem clímax | repique médio (ATR) com × sem |
  |---|---|---|---|
  | 30m | 51% (n=455) | 77% | 1,81 × 1,66 |
  | 1h | 43% (n=286) | 78% | 2,18 × 1,68 |
  | 2h | 39% (n=143) | 79% | 1,92 × 1,70 |
  | 4h | 54% (n=61) | 78% | 1,59 × 1,72 |
  1h e 2h são os melhores; 4h não serve. Mesmo com o clímax, ~4 em 10 ainda fazem fundo novo: é sinal para
  realizar/proteger, não para virar a mão. (Com só BTC e SOL o 2h tinha dado 9% — amostra pequena, exagerava.)

## Visão do usuário (05/12) — um único setup, cada robô num tempo gráfico
- O Daniel usa os indicadores do Bruno: **SuperTrend**, as **SMAs** e, como comandante maior, o **volume**, sempre
  lidos em vários tempos gráficos para operar no tempo escolhido.
- Tudo faz parte de um mesmo setup. Cada robô deve ser ajustado para um tempo gráfico; o **Radar** vira o
  vigilante dos movimentos maiores.
- **Sniper: não mexer agora** (está indo bem).
- Nos outros robôs: antes de mudar código, **juntar as informações** (dicas do Daniel, do Bruno, prints, trades
  reais) para entender melhor como usar os indicadores a nosso favor. As ideias de regra ficam anotadas "a decidir".

## Instalação de 05/12 — os 4 robôs atualizados, credenciais em arquivo à parte
- Instalados e confirmados ("online" no Telegram e no Gmail): Sniper e Radar BTC (SillyDev, `app.py`),
  ST Large Spread e Ásia (Wispbyte, `robo_st200.py`/`robo_asia.py` com `iniciar.py`).
- Token, chat_id, Gmail e senha de app ficam em `credenciais_sniper.txt`, `credenciais_radar.txt`,
  `credenciais_st200.txt` e `credenciais_asia.txt`, ao lado do robô em cada servidor (não vão para o repositório).
- Cópias dos 4 `credenciais_*.txt` guardadas pelo usuário no Mac, **na pasta do robô Sniper** (para reenviar se
  um servidor for recriado).
- **Próximas atualizações: é só trocar o arquivo .py** do robô e reiniciar. Não apagar os `state_*.json` / `state.json`
  (placar) nem os `credenciais_*.txt`.

## App "Alertas Crypto" do grupo (05/12, 15:04) — o alerta vem ANTES do pullback
- O app novo do grupo tem abas de **30 min, 2 h e 4 h** e lista avisos assim: horário, moeda (ex.: ORCAUSDT.P 1,042;
  JUPUSDT.P; ENAUSDT.P), bolinha verde e o volume da vela: "🔥 volume forte 1,6× / 1,8× / 1,9×" ou "volume normal 1,2×".
- Daniel: **"Esses são os alertas antes do pullback. Não esqueça disso."** → o aviso do app não é entrada; é o começo
  do movimento. A entrada é no pullback que vem depois.
- Comparação com os nossos robôs (observação do usuário): aqui o alerta já sai **depois** do pullback, com entrada
  (Fibo 0,5/0,618), stop e alvos. O aviso do app equivale à 1ª etapa do nosso setup (rompimento da SMA 21 com
  volume), que os robôs já detectam por dentro e não mandam.
- Números a guardar: o app chama de "forte" volume ≥ ~1,5× a média e de "normal" ~1,2×. O nosso rompimento exige
  ≥ 1,0× (a linha azul).
- Pré-aviso ("rompeu com volume forte, esperando o pullback"): **descartado pelo usuário (05/12)** — viria muita
  mensagem. Fica como está: os robôs só avisam depois do pullback, com a ordem pronta.

## FVG (Fair Value Gap) — por que o preço costuma voltar (06/12)
- 3 velas: a do meio é uma vela de força; na alta, o FVG é o buraco entre a máxima da 1ª e a mínima da 3ª (na queda,
  entre a mínima da 1ª e a máxima da 3ª). Ali o preço passou rápido, quase só um lado negociou.
- Por que volta: (1) quem fez o movimento fecha a posição depois — o vendido recompra para realizar/cobrir, o comprado
  vende — e esse fluxo contrário puxa o preço de volta; (2) os grandes não conseguem montar tudo na explosão e deixam
  ordens limitadas na região do buraco; (3) com poucos negócios naqueles preços, o mercado volta para "achar" liquidez.
- Não é regra: em tendência forte o buraco fica aberto; muitas vezes só preenche até o meio (50% do FVG).
- Ligação com o nosso setup: o pullback na Fibo 0,5/0,618 depois do rompimento com volume costuma cair na região do
  FVG da vela de rompimento.

## Meta combinada
Semana positiva em R, escolhendo as ordens por critério (não no olho). Objetivo do usuário: ao menos duas operações
de sucesso por dia — caminho: descobrir pelos relatórios quais robôs/tipos/notas acertam mais o TP1.
