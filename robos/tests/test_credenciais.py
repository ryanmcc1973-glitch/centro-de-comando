"""Credenciais num arquivo à parte (credenciais_<robô>.txt): atualizar o robô é só trocar o .py."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import radar_btc  # noqa: E402
import robo_asia  # noqa: E402
import robo_sniper  # noqa: E402
import robo_st200  # noqa: E402

CASES = ((robo_sniper, "credenciais_sniper.txt"), (robo_asia, "credenciais_asia.txt"),
         (robo_st200, "credenciais_st200.txt"), (radar_btc, "credenciais_radar.txt"))
TEXT = ("# dados do bot\nTELEGRAM_TOKEN=123:abc\nTELEGRAM_CHAT_ID=-100999\n"
        "EMAIL_TO=robos@example.com\nEMAIL_APP_PASSWORD=abcd efgh ijkl mnop\n")


class CredenciaisTests(unittest.TestCase):
    def test_each_robot_reads_its_own_file(self):
        for mod, name in CASES:
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(mod, "BASE_DIR", Path(tmp)):
                (Path(tmp) / name).write_text(TEXT, encoding="utf-8")
                cfg = mod.load_config()
                self.assertEqual(cfg.telegram_token, "123:abc", mod.__name__)
                self.assertEqual(cfg.telegram_chat_id, "-100999", mod.__name__)
                self.assertEqual(os.environ["EMAIL_TO"], "robos@example.com")  # o e-mail lê do ambiente

    def test_file_inside_credenciais_folder(self):
        for mod, name in CASES:
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(mod, "BASE_DIR", Path(tmp)):
                (Path(tmp) / "credenciais").mkdir()
                (Path(tmp) / "credenciais" / name).write_text(TEXT, encoding="utf-8")
                self.assertEqual(mod.load_config().telegram_token, "123:abc", mod.__name__)

    def test_empty_template_falls_back_to_code(self):
        for mod, name in CASES:
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(mod, "BASE_DIR", Path(tmp)):
                (Path(tmp) / name).write_text("TELEGRAM_TOKEN=\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
                cfg = mod.load_config()
                self.assertEqual(cfg.telegram_token, "", mod.__name__)  # o código está com COLE_AQUI


if __name__ == "__main__":
    unittest.main()
