"""Liga os robôs (Ásia, Sniper, ST Large Spread) que estiverem na mesma pasta e religa quem cair.

Coloque este arquivo na mesma pasta dos robôs e use como
comando de inicialização:  pip install -r requirements.txt && python3 -u iniciar.py
"""
import subprocess
import sys
import time
from pathlib import Path

PASTA = Path(__file__).resolve().parent
ROBOS = ["robo_asia.py", "robo_sniper.py", "robo_st200.py"]  # liga os que estiverem na pasta


def ligar(nome):
    print(f"[iniciar] ligando {nome}", flush=True)
    return subprocess.Popen([sys.executable, "-u", str(PASTA / nome)], cwd=PASTA)


def main():
    robos = {nome: ligar(nome) for nome in ROBOS if (PASTA / nome).exists()}
    if not robos:
        sys.exit("[iniciar] nenhum robô encontrado nesta pasta")
    while True:
        time.sleep(30)
        for nome, proc in robos.items():
            if proc.poll() is not None:
                print(f"[iniciar] {nome} parou (código {proc.returncode}); religando", flush=True)
                robos[nome] = ligar(nome)


if __name__ == "__main__":
    main()
