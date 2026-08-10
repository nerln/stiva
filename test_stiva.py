#!/usr/bin/env python3
"""Collaudo di stiva. Nessuna dipendenza: python3 test_stiva.py

Gli invarianti che questi collaudi difendono, in ordine di gravita':
  1. non si cancella niente prima che la verifica sia passata
  2. la traccia (briciola + manifesto) si scrive PRIMA della rimozione
  3. rieseguire lo stesso piano non fa danni
  4. senza token valido non si esegue
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

QUI = Path(__file__).parent
STIVA = QUI / "stiva.py"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stiva-test-"))
        self.sorgente = self.tmp / "drive"
        self.archivio = self.tmp / "ssd"
        self.stato = self.tmp / "stato"
        (self.sorgente / "Personale" / "Backup").mkdir(parents=True)
        (self.sorgente / "Lavoro").mkdir(parents=True)
        self.archivio.mkdir()

        self.grosso = self.sorgente / "Personale" / "Backup" / "grosso.zip"
        self.grosso.write_bytes(b"x" * 2_000_000)
        self.piccolo = self.sorgente / "Lavoro" / "piccolo.txt"
        self.piccolo.write_text("ciao")
        self.cartella = self.sorgente / "Lavoro" / "materiale"
        self.cartella.mkdir()
        (self.cartella / "a.bin").write_bytes(b"a" * 500_000)
        (self.cartella / "b.bin").write_bytes(b"b" * 300_000)
        self.nativo = self.sorgente / "Lavoro" / "documento.gdoc"
        self.nativo.write_text('{"url": "https://docs.google.com/..."}')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stiva(self, *argomenti):
        ambiente = dict(os.environ, STIVA_STATO=str(self.stato))
        return subprocess.run(
            [sys.executable, str(STIVA), *argomenti],
            capture_output=True, text=True, env=ambiente,
        )

    def scrivi_piano(self, voci, verifica="dimensione", nome="piano.toml"):
        righe = [
            "versione = 1",
            f'sorgente = "{self.sorgente}"',
            "[archivio]",
            f'radice = "{self.archivio}"',
            'etichetta = "collaudo"',
            "[predefiniti]",
            f'verifica = "{verifica}"',
            "briciole = true",
        ]
        for percorso, motivo in voci:
            righe += ["[[voce]]", f'percorso = "{percorso}"', f'motivo = "{motivo}"']
        p = self.tmp / nome
        p.write_text("\n".join(righe))
        return p

    def token_di(self, piano):
        r = self.stiva("ispeziona", str(piano))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for riga in r.stdout.splitlines():
            if "Token:" in riga:
                return riga.split("Token:")[1].strip()
        self.fail("nessun token emesso")


class TestIspezione(Base):
    def test_ispezione_pulita_emette_token(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        r = self.stiva("ispeziona", str(piano))
        self.assertEqual(r.returncode, 0)
        self.assertIn("Token:", r.stdout)

    def test_percorso_inesistente_blocca(self):
        piano = self.scrivi_piano([("Personale/Backup/fantasma.zip", "x")])
        r = self.stiva("ispeziona", str(piano))
        self.assertEqual(r.returncode, 1)
        self.assertIn("non esiste", r.stdout)
        self.assertNotIn("Token:", r.stdout)

    def test_nativo_google_rifiutato(self):
        piano = self.scrivi_piano([("Lavoro/documento.gdoc", "x")])
        r = self.stiva("ispeziona", str(piano))
        self.assertEqual(r.returncode, 1)
        self.assertIn("nativo Google", r.stdout)

    def test_avvisa_sul_cestino(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        r = self.stiva("ispeziona", str(piano))
        self.assertIn("cestino", r.stdout.lower())


class TestCancello(Base):
    def test_prova_non_tocca_niente(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        r = self.stiva("esegui", str(piano))
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self.grosso.exists(), "la prova ha cancellato l'originale")
        self.assertEqual(list(self.archivio.rglob("*.zip")), [])

    def test_senza_token_non_esegue(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        r = self.stiva("esegui", str(piano), "--esegui")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.grosso.exists())

    def test_token_sbagliato_non_esegue(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        r = self.stiva("esegui", str(piano), "--esegui", "--token", "sbagliato")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.grosso.exists())

    def test_piano_modificato_invalida_il_token(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "vecchio")])
        token = self.token_di(piano)
        # cambio il piano dopo l'ispezione: e' l'attacco che il token deve fermare
        self.scrivi_piano(
            [("Personale/Backup/grosso.zip", "vecchio"), ("Lavoro/piccolo.txt", "aggiunto")]
        )
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.piccolo.exists(), "ha spostato una voce aggiunta di nascosto")


class TestSpostamento(Base):
    def test_file_spostato_verificato_con_briciola(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "backup vecchio")])
        token = self.token_di(piano)
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)

        copia = self.archivio / "Personale/Backup/grosso.zip"
        self.assertTrue(copia.exists(), "la copia non c'e'")
        self.assertEqual(copia.stat().st_size, 2_000_000)
        self.assertFalse(self.grosso.exists(), "l'originale non e' stato rimosso")

        briciola = self.grosso.with_name("grosso.zip.SPOSTATO.md")
        self.assertTrue(briciola.exists(), "manca la briciola")
        testo = briciola.read_text()
        self.assertIn(str(copia), testo)
        self.assertIn("backup vecchio", testo)
        self.assertIn("collaudo", testo)

    def test_cartella_spostata_lascia_nota_dentro(self):
        piano = self.scrivi_piano([("Lavoro/materiale", "materiale freddo")])
        token = self.token_di(piano)
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)

        self.assertTrue((self.archivio / "Lavoro/materiale/a.bin").exists())
        self.assertTrue(self.cartella.exists(), "la cartella doveva restare")
        self.assertFalse((self.cartella / "a.bin").exists())
        self.assertTrue((self.cartella / "DOVE-SONO-FINITI-I-FILE.md").exists())

    def test_manifesto_scritto(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "motivo mio")])
        token = self.token_di(piano)
        self.stiva("esegui", str(piano), "--esegui", "--token", token)

        manifesto = self.stato / "manifesto.jsonl"
        self.assertTrue(manifesto.exists())
        voci = [json.loads(r) for r in manifesto.read_text().splitlines() if r.strip()]
        self.assertEqual(len(voci), 1)
        self.assertEqual(voci[0]["percorso"], "Personale/Backup/grosso.zip")
        self.assertEqual(voci[0]["byte"], 2_000_000)
        self.assertEqual(voci[0]["motivo"], "motivo mio")
        self.assertEqual(voci[0]["disco"], "collaudo")

    def test_riesecuzione_non_fa_danni(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "x")])
        token = self.token_di(piano)
        self.stiva("esegui", str(piano), "--esegui", "--token", token)
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)
        self.assertEqual(r.returncode, 0)
        self.assertIn("gia' fatto", r.stdout)
        voci = [json.loads(x) for x in (self.stato / "manifesto.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len(voci), 1, "ha annotato due volte lo stesso spostamento")

    def test_sha256_verifica(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "x")], verifica="sha256")
        token = self.token_di(piano)
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(self.grosso.exists())


class TestRitrovaERipristina(Base):
    def sposta_grosso(self):
        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "backup del 2022")])
        token = self.token_di(piano)
        self.stiva("esegui", str(piano), "--esegui", "--token", token)

    def test_ritrova_per_pezzo_di_nome(self):
        self.sposta_grosso()
        r = self.stiva("ritrova", "grosso")
        self.assertEqual(r.returncode, 0)
        self.assertIn(str(self.archivio), r.stdout)
        self.assertIn("raggiungibile adesso", r.stdout)

    def test_ritrova_per_motivo(self):
        self.sposta_grosso()
        r = self.stiva("ritrova", "2022")
        self.assertEqual(r.returncode, 0)
        self.assertIn("grosso.zip", r.stdout)

    def test_stato_riassume(self):
        self.sposta_grosso()
        r = self.stiva("stato")
        self.assertEqual(r.returncode, 0)
        self.assertIn("collaudo", r.stdout)
        self.assertIn("grosso.zip", r.stdout)

    def test_ripristina_rimette_a_posto(self):
        self.sposta_grosso()
        self.assertFalse(self.grosso.exists())
        r = self.stiva("ripristina", "grosso")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(self.grosso.exists(), "non ha rimesso il file")
        self.assertEqual(self.grosso.stat().st_size, 2_000_000)
        self.assertFalse(self.grosso.with_name("grosso.zip.SPOSTATO.md").exists(),
                         "la briciola doveva sparire")
        self.assertTrue((self.archivio / "Personale/Backup/grosso.zip").exists(),
                        "la copia in archivio non va toccata")


class TestVerificaFallita(Base):
    def test_originale_resta_se_la_copia_e_sbagliata(self):
        """Se la destinazione contiene gia' un file diverso con lo stesso nome,
        la verifica deve accorgersene e l'originale non si tocca."""
        falsa = self.archivio / "Personale/Backup/grosso.zip"
        falsa.parent.mkdir(parents=True)
        falsa.write_bytes(b"y" * 999)
        falsa.chmod(0o444)
        os.chmod(falsa.parent, 0o555)  # rende la sovrascrittura impossibile

        piano = self.scrivi_piano([("Personale/Backup/grosso.zip", "x")])
        token = self.token_di(piano)
        r = self.stiva("esegui", str(piano), "--esegui", "--token", token)

        os.chmod(falsa.parent, 0o755)
        self.assertTrue(self.grosso.exists(),
                        "ha cancellato l'originale nonostante la copia non fosse buona")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
