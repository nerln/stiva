#!/usr/bin/env python3
"""Collaudo del riaggancio delle sessioni di Claude Code.

L'invariante che difendono: si riscrive SOLO il campo cwd. Il contenuto dei
messaggi e' cronologia e non va falsificato, nemmeno quando cita il vecchio
percorso.
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import claude_workspace as cw


class TestSlug(unittest.TestCase):
    def test_regola_sui_casi_veri(self):
        casi = [
            ("/Users/x/Il mio Drive/MONTAGGIO_VIDEO", "-Users-x-Il-mio-Drive-MONTAGGIO-VIDEO"),
            ("/Users/x/Library/CloudStorage/GoogleDrive-tizio.caio99@gmail.com/Il mio Drive",
             "-Users-x-Library-CloudStorage-GoogleDrive-tizio-caio99-gmail-com-Il-mio-Drive"),
            ("/Volumes/SSD/Archivio/Video/MONTAGGIO_VIDEO",
             "-Volumes-SSD-Archivio-Video-MONTAGGIO-VIDEO"),
        ]
        for percorso, atteso in casi:
            self.assertEqual(cw.slug(percorso), atteso, percorso)

    def test_regola_verificata_contro_la_macchina(self):
        """Se la regola fosse sbagliata, le cartelle vere non combacerebbero."""
        giusti, totali = cw.verifica_regola()
        if totali == 0:
            self.skipTest("nessun progetto registrato su questa macchina")
        self.assertGreaterEqual(giusti / totali, 0.8,
                                f"la regola di slug combacia solo su {giusti}/{totali}")


class TestMigrazione(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cw-test-"))
        self.progetti_veri = cw.PROGETTI
        cw.PROGETTI = self.tmp / "projects"
        cw.PROGETTI.mkdir(parents=True)
        self.config_vera = cw.CONFIG
        cw.CONFIG = self.tmp / "claude.json"

        self.vecchio = "/tmp/finto/vecchia-casa"
        self.nuovo = "/tmp/finto/nuova-casa"
        d = cw.PROGETTI / cw.slug(self.vecchio)
        d.mkdir()
        righe = [
            {"type": "user", "cwd": self.vecchio, "message": {"text": "ciao"}},
            {"type": "assistant", "cwd": self.vecchio, "message": {"text": "ho letto /tmp/finto/vecchia-casa/x.py"}},
            {"type": "assistant", "cwd": "/altrove", "message": {"text": "sessione altrove"}},
            {"type": "queue-operation", "content": "senza cwd"},
        ]
        (d / "sessione-1.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in righe) + "\n"
        )
        cw.CONFIG.write_text(json.dumps({"projects": {self.vecchio: {"nota": "roba"}}}))

    def tearDown(self):
        cw.PROGETTI = self.progetti_veri
        cw.CONFIG = self.config_vera
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_prova_non_tocca_niente(self):
        esito = cw.migra(self.vecchio, self.nuovo, applica=False)
        self.assertEqual(esito["sessioni"], 1)
        self.assertFalse((cw.PROGETTI / cw.slug(self.nuovo)).exists())

    def test_copia_e_riscrive_solo_cwd(self):
        esito = cw.migra(self.vecchio, self.nuovo, applica=True)
        self.assertEqual(esito["righe_cwd"], 2)

        nuova = cw.PROGETTI / cw.slug(self.nuovo) / "sessione-1.jsonl"
        righe = [json.loads(r) for r in nuova.read_text().splitlines() if r.strip()]

        self.assertEqual(righe[0]["cwd"], self.nuovo)
        self.assertEqual(righe[1]["cwd"], self.nuovo)
        self.assertEqual(righe[2]["cwd"], "/altrove", "ha toccato una riga di un'altra sessione")
        self.assertNotIn("cwd", righe[3])

        # il contenuto storico non si tocca, nemmeno se cita il vecchio percorso
        self.assertIn("/tmp/finto/vecchia-casa/x.py", righe[1]["message"]["text"])

    def test_la_vecchia_resta_intatta(self):
        cw.migra(self.vecchio, self.nuovo, applica=True)
        vecchia = cw.PROGETTI / cw.slug(self.vecchio) / "sessione-1.jsonl"
        self.assertTrue(vecchia.exists())
        righe = [json.loads(r) for r in vecchia.read_text().splitlines() if r.strip()]
        self.assertEqual(righe[0]["cwd"], self.vecchio, "ha modificato l'originale")

    def test_aggiorna_la_configurazione(self):
        esito = cw.migra(self.vecchio, self.nuovo, applica=True)
        self.assertTrue(esito["config"])
        dati = json.loads(cw.CONFIG.read_text())
        self.assertIn(self.nuovo, dati["projects"])
        self.assertNotIn(self.vecchio, dati["projects"])
        self.assertTrue(list(self.tmp.glob("claude.json.bak-*")), "manca il backup")

    def test_non_sovrascrive_una_destinazione_esistente(self):
        (cw.PROGETTI / cw.slug(self.nuovo)).mkdir()
        esito = cw.migra(self.vecchio, self.nuovo, applica=True)
        self.assertIn("esiste", esito["stato"])
        self.assertEqual(esito["righe_cwd"], 0)

    def test_senza_sessioni_non_fa_niente(self):
        esito = cw.migra("/tmp/finto/mai-usata", "/tmp/finto/altra", applica=True)
        self.assertEqual(esito["sessioni"], 0)
        self.assertIn("nessuna sessione", esito["stato"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
