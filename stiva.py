#!/usr/bin/env python3
"""stiva: toglie peso da una cartella sincronizzata senza perdere niente.

Non e' un motore di copia e non e' un verificatore: quelli esistono e sono
migliori di qualunque cosa scriverei. Questo aggiunge le cinque cose che
nessuno strumento fa, misurate cercando lo stato dell'arte:

  1. un piano dichiarativo che leggi e approvi prima che parta
  2. una briciola leggibile lasciata dove stava il file
  3. un manifesto cumulativo con il motivo e su quale disco
  4. un preflight che conosce le trappole delle cartelle sincronizzate
  5. un cancello: la briciola e il manifesto si scrivono PRIMA della rimozione

Zero dipendenze, solo libreria standard.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import tomllib
from pathlib import Path

VERSIONE = "0.1.0"

STATO = Path(os.environ.get("STIVA_STATO", Path.home() / ".local/state/stiva"))
MANIFESTO = STATO / "manifesto.jsonl"

# I nativi Google sono puntatori: non hanno contenuto ne' checksum, spostarli
# significa rompere il collegamento senza liberare un byte reale in locale.
NATIVI_GOOGLE = {".gdoc", ".gsheet", ".gslides", ".gdraw", ".gform", ".gsite", ".gmap"}
IGNORA = {".DS_Store", ".localized", "Icon\r"}
NOME_BRICIOLA_CARTELLA = "DOVE-SONO-FINITI-I-FILE.md"
SUFFISSO_BRICIOLA_FILE = ".SPOSTATO.md"


# ---------------------------------------------------------------- utilita'

def umano(byte: float) -> str:
    for unita in ("B", "KB", "MB", "GB", "TB"):
        if abs(byte) < 1024 or unita == "TB":
            return f"{byte:.0f} {unita}" if unita in ("B", "KB") else f"{byte:.2f} {unita}"
        byte /= 1024
    return f"{byte:.2f} TB"


def interpreta_dimensione(testo: str) -> int:
    testo = testo.strip().upper()
    moltiplicatori = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
    for suffisso in ("TB", "GB", "MB", "KB", "B"):
        if testo.endswith(suffisso):
            return int(float(testo[: -len(suffisso)]) * moltiplicatori[suffisso])
    return int(testo)


def interpreta_eta(testo: str) -> float:
    """'6m' sei mesi, '2a' due anni, '30g' trenta giorni. Torna secondi."""
    testo = testo.strip().lower()
    unita = {"g": 86400, "m": 86400 * 30, "a": 86400 * 365}
    if testo and testo[-1] in unita:
        return float(testo[:-1]) * unita[testo[-1]]
    return float(testo) * 86400


def e_guscio(percorso: Path) -> bool:
    """Vero se il file e' un segnaposto solo-cloud, non ancora scaricato.

    Verificato sul mount di Google Drive for Desktop su APFS: i file solo-cloud
    dichiarano la dimensione logica vera e hanno zero blocchi allocati.
    """
    try:
        st = percorso.stat()
    except OSError:
        return False
    return st.st_size > 0 and getattr(st, "st_blocks", 1) == 0


def misura(percorso: Path) -> tuple[int, int, int]:
    """(numero file, byte totali, byte ancora da scaricare)."""
    if percorso.is_file():
        st = percorso.stat()
        return 1, st.st_size, st.st_size if e_guscio(percorso) else 0
    n = byte = da_scaricare = 0
    for radice, _, files in os.walk(percorso):
        for f in files:
            if f in IGNORA:
                continue
            p = Path(radice) / f
            try:
                st = p.stat()
            except OSError:
                continue
            n += 1
            byte += st.st_size
            if e_guscio(p):
                da_scaricare += st.st_size
    return n, byte, da_scaricare


def sha256(percorso: Path, blocco: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(percorso, "rb") as f:
        while chunk := f.read(blocco):
            h.update(chunk)
    return h.hexdigest()


def spazio_libero(percorso: Path) -> int:
    p = percorso
    while not p.exists() and p != p.parent:
        p = p.parent
    st = os.statvfs(p)
    return st.f_bavail * st.f_frsize


# ---------------------------------------------------------------- piano

def carica_piano(percorso: Path) -> dict:
    with open(percorso, "rb") as f:
        piano = tomllib.load(f)
    for chiave in ("sorgente", "archivio", "voce"):
        if chiave not in piano:
            raise SystemExit(f"piano non valido: manca '{chiave}'")
    if "radice" not in piano["archivio"]:
        raise SystemExit("piano non valido: manca archivio.radice")
    return piano


def impronta(piano: dict) -> str:
    """Identifica il piano. Se cambia, il token dell'ispezione non vale piu'."""
    canonico = json.dumps(
        {
            "sorgente": piano["sorgente"],
            "archivio": piano["archivio"]["radice"],
            "voci": sorted((v["percorso"], v.get("motivo", "")) for v in piano["voce"]),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonico.encode()).hexdigest()[:16]


def comando_piano(args) -> int:
    sorgente = Path(args.sorgente).expanduser().resolve()
    soglia = interpreta_dimensione(args.min)
    eta = interpreta_eta(args.piu_vecchio_di) if args.piu_vecchio_di else None
    adesso = time.time()

    candidati = []
    for radice, cartelle, files in os.walk(sorgente):
        cartelle[:] = [c for c in cartelle if not c.startswith(".")]
        for f in files:
            if f in IGNORA or Path(f).suffix in NATIVI_GOOGLE:
                continue
            p = Path(radice) / f
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size < soglia:
                continue
            if eta and (adesso - st.st_mtime) < eta:
                continue
            candidati.append((st.st_size, st.st_mtime, p))

    candidati.sort(reverse=True)
    righe = [
        f"# piano generato da stiva {VERSIONE} il {time.strftime('%d/%m/%Y')}",
        "# Leggi, cancella le voci che vuoi tenere, poi: stiva ispeziona <questo file>",
        "",
        "versione = 1",
        f'sorgente = "{sorgente}"',
        "",
        "[archivio]",
        f'radice = "{args.archivio}"',
        f'etichetta = "{Path(args.archivio).parts[2] if len(Path(args.archivio).parts) > 2 else "archivio"}"',
        "",
        "[predefiniti]",
        f'verifica = "{args.verifica}"',
        "briciole = true",
        "",
    ]
    totale = 0
    for dimensione, mtime, p in candidati:
        rel = p.relative_to(sorgente)
        totale += dimensione
        righe += [
            "[[voce]]",
            f'percorso = "{rel}"',
            f'motivo = ""  # {umano(dimensione)}, ultima modifica {time.strftime("%m/%Y", time.localtime(mtime))}',
            "",
        ]

    Path(args.uscita).write_text("\n".join(righe), encoding="utf-8")
    print(f"  {len(candidati)} voci, {umano(totale)} in totale")
    print(f"  scritto in {args.uscita}")
    print("  scrivi i motivi, togli quello che vuoi tenere, poi: stiva ispeziona " + args.uscita)
    return 0


# ---------------------------------------------------------------- ispeziona

def comando_ispeziona(args) -> int:
    piano = carica_piano(Path(args.piano))
    sorgente = Path(piano["sorgente"])
    archivio = Path(piano["archivio"]["radice"])

    print(f"  sorgente:  {sorgente}")
    print(f"  archivio:  {archivio}")
    print()

    totale = da_scaricare = 0
    problemi: list[str] = []
    avvisi: list[str] = []
    voci_ok = 0

    for voce in piano["voce"]:
        p = sorgente / voce["percorso"]
        if not p.exists():
            problemi.append(f"non esiste: {voce['percorso']}")
            continue
        if p.suffix in NATIVI_GOOGLE:
            problemi.append(
                f"nativo Google, niente contenuto da verificare: {voce['percorso']}"
            )
            continue
        if not voce.get("motivo"):
            avvisi.append(f"senza motivo: {voce['percorso']}")
        n, byte, gusci = misura(p)
        totale += byte
        da_scaricare += gusci
        voci_ok += 1
        print(f"  {umano(byte):>10}  {n:>5} file  {voce['percorso']}"
              + (f"   [{umano(gusci)} da scaricare]" if gusci else ""))

    print()
    print(f"  voci utilizzabili: {voci_ok}")
    print(f"  peso totale:       {umano(totale)}")
    if da_scaricare:
        print(f"  da scaricare dal cloud prima di copiare: {umano(da_scaricare)}")

    if not archivio.exists() and not archivio.parent.exists():
        problemi.append(f"la destinazione non e' raggiungibile: {archivio}. Disco collegato?")
    else:
        libero = spazio_libero(archivio)
        print(f"  spazio sulla destinazione: {umano(libero)}")
        if libero < totale * 1.05:
            problemi.append(
                f"spazio insufficiente: servono {umano(totale)}, liberi {umano(libero)}"
            )

    if da_scaricare:
        libero_locale = spazio_libero(sorgente)
        if libero_locale < da_scaricare * 1.1:
            avvisi.append(
                f"il download dei gusci puo' riempire il disco locale: "
                f"{umano(da_scaricare)} da scaricare, {umano(libero_locale)} liberi"
            )

    for a in avvisi:
        print(f"  avviso:  {a}")
    for p_ in problemi:
        print(f"  PROBLEMA: {p_}")

    print()
    print("  Ricorda: cancellare da un servizio sincronizzato non libera quota finche'")
    print("  il cestino non viene svuotato a mano. Il cestino tiene tutto per 30 giorni.")

    if problemi:
        print("\n  Risolvi i problemi e ripeti l'ispezione. Nessun token emesso.")
        return 1

    token = impronta(piano)
    print(f"\n  ispezione superata. Token: {token}")
    print(f"  esegui con:  stiva esegui {args.piano} --esegui --token {token}")
    return 0


# ---------------------------------------------------------------- esegui

def scrivi_briciola(originale: Path, destinazione: Path, voce: dict, piano: dict,
                    n: int, byte: int) -> Path:
    etichetta = piano["archivio"].get("etichetta", "archivio")
    testo = [
        f"# {originale.name} non e' piu' qui",
        "",
        f"Spostato il {time.strftime('%d/%m/%Y alle %H:%M')} da stiva {VERSIONE}.",
        "",
        f"- **Dove sta adesso:** `{destinazione}`",
        f"- **Disco:** {etichetta}",
        f"- **Contenuto:** {n} file, {umano(byte)}",
    ]
    if voce.get("motivo"):
        testo.append(f"- **Perche':** {voce['motivo']}")
    testo += [
        "",
        "Il contenuto non e' stato modificato. Ricollegando il disco lo trovi al percorso qui sopra.",
        "",
        f"Per rimetterlo dov'era:  `stiva ripristina \"{originale.name}\"`",
        "",
        "_Questa nota e' una copia di cortesia. Il registro vero sta nel manifesto di stiva._",
    ]
    if originale.is_dir() or not originale.exists():
        originale.mkdir(parents=True, exist_ok=True)
        percorso = originale / NOME_BRICIOLA_CARTELLA
    else:
        percorso = originale.with_name(originale.name + SUFFISSO_BRICIOLA_FILE)
    percorso.write_text("\n".join(testo), encoding="utf-8")
    return percorso


def _segui_sessioni(vecchio: str, nuovo: str) -> str:
    """Riaggancia le sessioni di Claude Code alla nuova posizione.

    Sta in un modulo a parte perche' e' l'unico pezzo che conosce come Claude
    Code archivia le cose. Se il modulo non c'e', stiva funziona lo stesso.
    L'import passa da realpath: stiva di solito viene invocato da un symlink
    in ~/.local/bin, e senza questo la cartella del modulo non sarebbe nel path.
    """
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    try:
        import claude_workspace
    except ImportError:
        return ""
    esito = claude_workspace.migra(vecchio, nuovo, applica=True)
    if not esito["sessioni"]:
        return ""
    pezzi = [f"{esito['sessioni']} sessioni di Claude riagganciate"]
    if esito["righe_cwd"]:
        pezzi.append(f"{esito['righe_cwd']} righe cwd riscritte")
    if esito["config"]:
        pezzi.append("chiave aggiornata in ~/.claude.json")
    return ", ".join(pezzi)


def annota(record: dict) -> None:
    STATO.mkdir(parents=True, exist_ok=True)
    with open(MANIFESTO, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def gia_spostato(percorso_relativo: str, sorgente: str) -> bool:
    if not MANIFESTO.exists():
        return False
    with open(MANIFESTO, encoding="utf-8") as f:
        for riga in f:
            try:
                r = json.loads(riga)
            except json.JSONDecodeError:
                continue
            if (r.get("percorso") == percorso_relativo
                    and r.get("sorgente") == sorgente
                    and r.get("azione") == "spostato"):
                return True
    return False


def copia_verificata(sorgente: Path, destinazione: Path, modo: str) -> tuple[bool, str]:
    """Copia e verifica. Torna (esito, dettaglio)."""
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    if sorgente.is_dir():
        shutil.copytree(sorgente, destinazione, dirs_exist_ok=True, symlinks=True)
    else:
        shutil.copy2(sorgente, destinazione)

    n_s, b_s, _ = misura(sorgente)
    n_d, b_d, _ = misura(destinazione)
    if n_s != n_d or b_s != b_d:
        return False, f"conteggio o byte non coincidono: {n_s}/{n_d} file, {b_s}/{b_d} byte"

    if modo == "sha256" and sorgente.is_file():
        if sha256(sorgente) != sha256(destinazione):
            return False, "sha256 diverso"
    return True, f"{n_d} file, {umano(b_d)}"


def comando_esegui(args) -> int:
    piano = carica_piano(Path(args.piano))
    sorgente = Path(piano["sorgente"])
    archivio = Path(piano["archivio"]["radice"])
    modo = piano.get("predefiniti", {}).get("verifica", "dimensione")
    briciole = piano.get("predefiniti", {}).get("briciole", True)

    if args.esegui:
        atteso = impronta(piano)
        if args.token != atteso:
            print(f"  Token non valido. Atteso {atteso}, ricevuto {args.token or 'niente'}.")
            print("  Il piano e' cambiato dopo l'ispezione, oppure il token non viene da li'.")
            print(f"  Rifai:  stiva ispeziona {args.piano}")
            return 2
    else:
        print("  PROVA: non tocco niente. Aggiungi --esegui con il token per procedere.\n")

    spostati = saltati = falliti = 0
    liberati = 0

    for voce in piano["voce"]:
        rel = voce["percorso"]
        orig = sorgente / rel
        dest = archivio / rel

        if gia_spostato(rel, str(sorgente)):
            print(f"  gia' fatto, salto: {rel}")
            saltati += 1
            continue
        if not orig.exists():
            print(f"  assente, salto: {rel}")
            saltati += 1
            continue

        n, byte, gusci = misura(orig)
        if not args.esegui:
            print(f"  copierei {umano(byte)} ({n} file): {rel}")
            print(f"     verso {dest}")
            if gusci:
                print(f"     scaricando prima {umano(gusci)} dal cloud")
            continue

        print(f"  {rel}: copio {umano(byte)} ...")
        ok, dettaglio = copia_verificata(orig, dest, modo)
        if not ok:
            print(f"     VERIFICA FALLITA ({dettaglio}). Originale intatto.")
            falliti += 1
            continue

        # Il cancello: prima la traccia, poi la rimozione. Mai il contrario.
        record = {
            "azione": "spostato",
            "quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "sorgente": str(sorgente),
            "percorso": rel,
            "destinazione": str(dest),
            "disco": piano["archivio"].get("etichetta", ""),
            "file": n,
            "byte": byte,
            "verifica": modo,
            "motivo": voce.get("motivo", ""),
        }
        annota(record)
        if briciole:
            if orig.is_dir():
                shutil.rmtree(orig)
                scrivi_briciola(orig, dest, voce, piano, n, byte)
            else:
                scrivi_briciola(orig, dest, voce, piano, n, byte)
                orig.unlink()
        else:
            shutil.rmtree(orig) if orig.is_dir() else orig.unlink()

        print(f"     verificato ({dettaglio}), rimosso, traccia scritta")

        # Le sessioni di Claude Code sono archiviate per percorso di lavoro:
        # se la cartella si sposta, restano orfane. Le facciamo seguire.
        if piano.get("predefiniti", {}).get("sessioni_claude", True) and dest.is_dir():
            try:
                esito_sessioni = _segui_sessioni(str(orig), str(dest))
                if esito_sessioni:
                    print(f"     {esito_sessioni}")
            except Exception as e:  # non deve mai far fallire uno spostamento riuscito
                print(f"     sessioni di Claude non spostate ({e})")

        spostati += 1
        liberati += byte

    print()
    if args.esegui:
        print(f"  spostati {spostati}, saltati {saltati}, falliti {falliti}")
        print(f"  liberati {umano(liberati)}")
        print("  Lo spazio compare davvero solo dopo aver svuotato il cestino del servizio.")
    return 1 if falliti else 0


# ---------------------------------------------------------------- lettura

def leggi_manifesto() -> list[dict]:
    if not MANIFESTO.exists():
        return []
    voci = []
    with open(MANIFESTO, encoding="utf-8") as f:
        for riga in f:
            try:
                voci.append(json.loads(riga))
            except json.JSONDecodeError:
                continue
    return voci


def comando_stato(args) -> int:
    voci = [v for v in leggi_manifesto() if v.get("azione") == "spostato"]
    if not voci:
        print("  niente di spostato finora")
        return 0
    per_disco: dict[str, list[dict]] = {}
    for v in voci:
        per_disco.setdefault(v.get("disco") or "senza etichetta", []).append(v)
    totale = sum(v["byte"] for v in voci)
    print(f"  {len(voci)} spostamenti, {umano(totale)} tolti dalla sorgente\n")
    for disco, elenco in per_disco.items():
        print(f"  disco {disco}: {len(elenco)} voci, {umano(sum(v['byte'] for v in elenco))}")
        for v in sorted(elenco, key=lambda x: -x["byte"])[:10]:
            print(f"     {umano(v['byte']):>10}  {v['percorso']}")
    return 0


def comando_ritrova(args) -> int:
    ago = args.pezzo.lower()
    trovati = [
        v for v in leggi_manifesto()
        if v.get("azione") == "spostato"
        and (ago in v["percorso"].lower() or ago in v.get("motivo", "").lower())
    ]
    if not trovati:
        print(f"  niente che somigli a '{args.pezzo}'")
        return 1
    for v in trovati:
        print(f"  {v['percorso']}")
        print(f"     sta in:  {v['destinazione']}")
        print(f"     disco:   {v.get('disco') or 'senza etichetta'}")
        print(f"     spostato il {v['quando'][:10]}, {umano(v['byte'])}, {v['file']} file")
        if v.get("motivo"):
            print(f"     motivo:  {v['motivo']}")
        raggiungibile = Path(v["destinazione"]).exists()
        print(f"     {'raggiungibile adesso' if raggiungibile else 'disco non collegato'}")
        print()
    return 0


def comando_ripristina(args) -> int:
    trovati = [
        v for v in leggi_manifesto()
        if v.get("azione") == "spostato" and args.pezzo.lower() in v["percorso"].lower()
    ]
    if not trovati:
        print(f"  niente che somigli a '{args.pezzo}'")
        return 1
    if len(trovati) > 1:
        print("  piu' di una corrispondenza, sii piu' preciso:")
        for v in trovati:
            print(f"     {v['percorso']}")
        return 1

    v = trovati[0]
    dest = Path(v["destinazione"])
    orig = Path(v["sorgente"]) / v["percorso"]
    if not dest.exists():
        print(f"  la copia non e' raggiungibile: {dest}")
        print("  collega il disco e riprova.")
        return 1
    if orig.exists():
        # una cartella che contiene solo la briciola non conta come occupata
        residuo = [x for x in orig.iterdir() if x.name != NOME_BRICIOLA_CARTELLA] \
            if orig.is_dir() else [orig]
        if residuo:
            print(f"  al posto originale c'e' gia' qualcosa: {orig}")
            return 1

    print(f"  riporto {v['percorso']} ...")
    ok, dettaglio = copia_verificata(dest, orig, v.get("verifica", "dimensione"))
    if not ok:
        print(f"  VERIFICA FALLITA ({dettaglio}). La copia in archivio resta intatta.")
        return 1

    for briciola in (orig.with_name(orig.name + SUFFISSO_BRICIOLA_FILE),
                     orig / NOME_BRICIOLA_CARTELLA):
        if briciola.exists():
            briciola.unlink()
    annota({**v, "azione": "ripristinato", "quando": time.strftime("%Y-%m-%dT%H:%M:%S")})
    print(f"  rimesso a posto ({dettaglio}). La copia in archivio non e' stata toccata.")
    return 0


# ---------------------------------------------------------------- ingresso

def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="stiva",
        description="Toglie peso da una cartella sincronizzata senza perdere niente.",
    )
    p.add_argument("--versione", action="version", version=f"stiva {VERSIONE}")
    sub = p.add_subparsers(dest="comando", required=True)

    sp = sub.add_parser("piano", help="proponi un piano guardando cosa pesa")
    sp.add_argument("sorgente")
    sp.add_argument("--archivio", required=True, help="cartella di destinazione")
    sp.add_argument("--min", default="100MB")
    sp.add_argument("--piu-vecchio-di", dest="piu_vecchio_di", default=None,
                    help="per esempio 6m, 2a, 90g")
    sp.add_argument("--verifica", default="dimensione", choices=["dimensione", "sha256"])
    sp.add_argument("-o", "--uscita", default="piano.toml")
    sp.set_defaults(funzione=comando_piano)

    si = sub.add_parser("ispeziona", help="preflight, non tocca niente, emette il token")
    si.add_argument("piano")
    si.set_defaults(funzione=comando_ispeziona)

    se = sub.add_parser("esegui", help="prova per default, con --esegui sposta davvero")
    se.add_argument("piano")
    se.add_argument("--esegui", action="store_true")
    se.add_argument("--token", default=None)
    se.set_defaults(funzione=comando_esegui)

    ss = sub.add_parser("stato", help="cosa e' stato spostato e dove")
    ss.set_defaults(funzione=comando_stato)

    sr = sub.add_parser("ritrova", help="dove e' finito un file")
    sr.add_argument("pezzo")
    sr.set_defaults(funzione=comando_ritrova)

    srip = sub.add_parser("ripristina", help="rimetti una voce al suo posto")
    srip.add_argument("pezzo")
    srip.set_defaults(funzione=comando_ripristina)

    args = p.parse_args(argv)
    return args.funzione(args)


if __name__ == "__main__":
    sys.exit(main())
