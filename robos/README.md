# Robôs em produção (cópias de 01/12, recebidas dos servidores)

Arquivo único por robô, sem os tokens do Telegram (preencha `TELEGRAM_TOKEN`/`TELEGRAM_CHAT_ID`, ou
`TOKEN`/`CHAT_ID` no Radar, antes de instalar).

| Arquivo | Robô | Onde roda | Estado |
|---|---|---|---|
| `robo_asia.py` | Robô Ásia (plano 19:00, sessão 21:00–05:00, fecha tudo às 05:00, filtro do BTC, stop máx. 8%) | Wispbyte | `state.json` |
| `robo_st200.py` | **Robô ST Large Spread** (ex-ST200, 03/12): setup do Sniper no 2h com volume a favor em 3 de 4 tempos (30m/2h/4h/D, com o D); contra o D: alvo na SuperTrend do D com espaço ≥ 8% e ≥ 4R; a favor do D: sem alvo fixo, sai pelo volume; stop na entrada em 1,5R e depois na SuperTrend do 2h; regras de volume de 04/12 | Wispbyte | `state_cacador.json` |
| `iniciar.py` | Liga Ásia, Sniper e ST200 que estiverem na pasta e religa quem cair | Wispbyte | — |
| `robo_sniper.py` | Sniper — setup Bruno Aguiar (SMA 21 + zona de ouro, 30m) | servidor do Sniper | `state_sniper_bruno.json` |
| `radar_btc.py` | **Radar BTC** (BTC e SOL no 30m: setups do Sniper e do ST200, cada um conferido pelo outro; ⭐⭐⭐/⭐⭐; barrados só simulados; regras de volume de 04/12 no Sniper do Radar) — instalar como `app.py` | SillyDev | `state_radar_btc.json` |
| `arquivo/robo_st200_v1.py` | SuperTrend 200 original (SMA 200, 15m a 6h); base do ST200 do Radar BTC | — | — |
| `arquivo/radar_lista_app.py` | Radar Lista antigo (substituído pelo Radar BTC em 01/12) | — | — |

Risco atual: 5 USDT por operação em todos.

Cópia no Gmail (03/12): todos mandam cada mensagem também por e-mail (assunto "[Robôs] ..."), para o Claude Duet
ler. Preencha `EMAIL_TO` e `EMAIL_APP_PASSWORD` (senha de app do Google) no topo de cada arquivo; com
`COLE_AQUI...` não manda. Usa smtp.gmail.com (porta 465, depois 587); se a hospedagem bloquear, o console mostra
"E-mail não enviado". Histórico de decisões: `docs/anotacoes.md`.

**Credenciais fora do código (05/12):** cada robô lê, da mesma pasta, um arquivo `credenciais_<robô>.txt`
(`credenciais_sniper.txt`, `credenciais_radar.txt`, `credenciais_st200.txt`, `credenciais_asia.txt`; ou dentro
de uma pasta `credenciais/` ao lado do robô) com
`TELEGRAM_TOKEN=`, `TELEGRAM_CHAT_ID=`, `EMAIL_TO=` e `EMAIL_APP_PASSWORD=` (um por linha). Ele vale por cima dos
campos do topo do `.py`, então os arquivos do repositório ficam sempre com `COLE_AQUI...` e atualizar um robô é só
trocar o `.py`. Os `credenciais_*.txt` estão no `.gitignore`.

O Radar BTC é montado com `python3 ferramentas/montar_radar_btc.py` a partir do Sniper e do ST200 original
(`arquivo/robo_st200_v1.py`; remonte depois de mudar um deles), aplicando na cópia do Sniper as regras de volume de
04/12 (`ferramentas/regras_volume.py`; o `robo_sniper.py` continua com o setup clássico).
Testes: `cd robos && python3 -m unittest tests.test_radar_btc tests.test_st_large_spread tests.test_regras_volume`.
