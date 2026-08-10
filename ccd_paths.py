#!/usr/bin/env python3
"""Corregge i percorsi di lavoro nel registro sessioni dell'app Claude.

Perche' esiste, separato da claude_workspace.py: Claude Code tiene DUE registri.
Il CLI archivia le trascrizioni in ~/.claude/projects/<percorso-slugificato>/.
L'app desktop tiene un file JSON per sessione sotto
~/Library/Application Support/Claude/claude-code-sessions/**/local_*.json,
con dentro `cwd` e `originCwd`. Sistemare solo il primo non cambia quello che
vedi nella lista sessioni dell'app: quelle restano a puntare al vuoto e l'app
propone di archiviarle.

Trappola pagata sul campo: mentre l'app gira, riscrive i suoi file dalla
memoria e si riprende le tue correzioni. Con --attendi lo script aspetta che
l'app sia chiusa e solo allora applica, cosi' la correzione regge.

Uso:
    python3 ccd_paths.py --elenca
    python3 ccd_paths.py <vecchio> <nuovo> [--esegui] [--attendi]
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

APP = Path.home() / "Library/Application Support/Claude"
SESSIONI = APP / "claude-code-sessions"
CONFIG = APP / "claude_desktop_config.json"
WORKTREES = APP / "git-worktrees.json"


def app_in_esecuzione() -> bool:
    """Vero se l'app desktop Claude e' aperta.

    Trappola pagata: `pgrep -f 'Claude.app/Contents/MacOS/Claude'` restituisce
    zero anche con l'app aperta, e un rilevamento sbagliato qui e' peggio di
    nessun guardiano, perche' scrive proprio mentre l'app puo' sovrascrivere.
    Il percorso dell'eseguibile letto da `ps` invece si vede sempre. Escludo di
    proposito il CLI, che gira da Application Support e ha un nome simile.
    """
    r = subprocess.run(["ps", "-Ao", "pid,comm"], capture_output=True, text=True)
    for riga in r.stdout.splitlines():
        if "/Applications/Claude.app/Contents/MacOS/Claude" in riga:
            return True
    return False


def file_sessione() -> list[Path]:
    return sorted(SESSIONI.rglob("local_*.json")) if SESSIONI.is_dir() else []


def elenca() -> int:
    rotte = []
    for f in file_sessione():
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        cwd = d.get("cwd", "")
        if cwd and not Path(cwd).exists():
            rotte.append((d.get("title", "?"), cwd, f))
    if not rotte:
        print("  nessuna sessione dell'app punta a una cartella sparita")
        return 0
    print(f"  {len(rotte)} sessioni con la cartella di lavoro sparita:")
    for titolo, cwd, _ in rotte:
        print(f"    {titolo[:50]}")
        print(f"      {cwd}")
    return 0


def sostituisci(o, vecchio: str, nuovo: str):
    """Sostituisce anche dentro le chiavi: l'app ci mette i percorsi."""
    if isinstance(o, str):
        return o.replace(vecchio, nuovo)
    if isinstance(o, dict):
        return {
            (k.replace(vecchio, nuovo) if isinstance(k, str) else k): sostituisci(v, vecchio, nuovo)
            for k, v in o.items()
        }
    if isinstance(o, list):
        return [sostituisci(v, vecchio, nuovo) for v in o]
    return o


def applica(vecchio: str, nuovo: str, stampo: str) -> int:
    toccati = 0
    bersagli = file_sessione() + [CONFIG, WORKTREES]
    for f in bersagli:
        if not f.is_file():
            continue
        testo = f.read_text()
        if vecchio not in testo:
            continue
        try:
            dati = json.loads(testo)
        except Exception:
            continue
        nuovi = sostituisci(dati, vecchio, nuovo)
        if nuovi == dati:
            continue
        shutil.copy2(f, f.with_suffix(f.suffix + f".bak-{stampo}"))
        f.write_text(json.dumps(nuovi, ensure_ascii=False, indent=2))
        json.loads(f.read_text())  # rivalida
        toccati += 1
        print(f"  corretto: {f.name}", flush=True)
    return toccati


MAPPA = Path.home() / ".config/stiva/ccd-percorsi.json"
PROGETTI_CLI = Path.home() / ".claude/projects"


def _slug(percorso: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9-]", "-", percorso)


def _ritira_cronologia_vecchia(vecchio: str, nuovo: str) -> None:
    """Toglie di mezzo la cartella di cronologia del percorso ormai sparito.

    Va fatto solo dopo aver smontato il ponte, e solo se ogni sessione che
    contiene esiste gia' sotto il percorso nuovo: altrimenti si perde
    cronologia. Non cancella: sposta in un deposito accanto.
    """
    vecchia = PROGETTI_CLI / _slug(vecchio)
    nuova = PROGETTI_CLI / _slug(nuovo)
    if not vecchia.is_dir() or not nuova.is_dir():
        return
    manca = [f.name for f in vecchia.glob("*.jsonl") if not (nuova / f.name).exists()]
    if manca:
        print(f"[{time.strftime('%F %T')}] NON ritiro {vecchia.name}: "
              f"{len(manca)} sessioni non sono nella nuova cartella", flush=True)
        return
    deposito = Path.home() / ".claude" / "projects-superati-2026-08-10"
    deposito.mkdir(exist_ok=True)
    destinazione = deposito / vecchia.name
    if destinazione.exists():
        shutil.rmtree(vecchia)
    else:
        shutil.move(str(vecchia), str(destinazione))
    print(f"[{time.strftime('%F %T')}] cronologia del vecchio percorso ritirata "
          f"(copia completa presente in {nuova.name})", flush=True)


def coppie_salvate() -> list[tuple[str, str]]:
    """Coppie vecchio->nuovo da riapplicare finche' servono."""
    if not MAPPA.is_file():
        return []
    try:
        return [(c["vecchio"], c["nuovo"]) for c in json.loads(MAPPA.read_text())]
    except Exception:
        return []


def ricorda(vecchio: str, nuovo: str) -> None:
    MAPPA.parent.mkdir(parents=True, exist_ok=True)
    coppie = [{"vecchio": v, "nuovo": n} for v, n in coppie_salvate()]
    if not any(c["vecchio"] == vecchio for c in coppie):
        coppie.append({"vecchio": vecchio, "nuovo": nuovo})
        MAPPA.write_text(json.dumps(coppie, ensure_ascii=False, indent=2))


def passata_se_chiusa() -> int:
    """Una passata sola: agisce solo se l'app e' chiusa. Per il LaunchAgent.

    Finche' l'app gira riscrive i suoi file dalla memoria, quindi correggere
    mentre e' aperta non serve a niente. Qui aspettiamo il momento buono.
    """
    if app_in_esecuzione():
        return 0
    coppie = coppie_salvate()
    if not coppie:
        return 0
    stampo = time.strftime("%Y%m%d-%H%M%S")
    totale = 0
    for vecchio, nuovo in coppie:
        if not Path(nuovo).is_dir():
            continue
        totale += applica(vecchio, nuovo, stampo)

    # Il ponte serve solo finche' l'app tiene il vecchio percorso in memoria.
    # Ad app chiusa la correzione regge davvero, quindi il ponte va tolto:
    # altrimenti resta un collegamento inerte nella radice del Drive.
    for vecchio, nuovo in coppie:
        p = Path(vecchio)
        if p.is_symlink() and str(Path(p.resolve())) == str(Path(nuovo).resolve()):
            p.unlink()
            print(f"[{time.strftime('%F %T')}] ponte temporaneo rimosso: {vecchio}", flush=True)
            _ritira_cronologia_vecchia(vecchio, nuovo)

    if totale:
        print(f"[{time.strftime('%F %T')}] app chiusa: {totale} file corretti", flush=True)
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if "--se-chiusa" in argv:
        return passata_se_chiusa()
    if "--elenca" in argv:
        return elenca()

    posizionali = [a for a in argv if not a.startswith("--")]
    if len(posizionali) != 2:
        print(__doc__)
        return 1
    vecchio, nuovo = posizionali
    if not Path(nuovo).is_dir():
        print(f"  la nuova cartella non esiste: {nuovo}")
        return 1

    if not ("--esegui" in argv):
        n = sum(1 for f in file_sessione() + [CONFIG, WORKTREES]
                if f.is_file() and vecchio in f.read_text())
        print(f"  prova: {n} file da correggere. Aggiungi --esegui.")
        return 0

    if "--attendi" in argv:
        print("  aspetto che l'app Claude venga chiusa...", flush=True)
        while app_in_esecuzione():
            time.sleep(20)
        time.sleep(5)  # lascio finire la scrittura di chiusura
        print("  app chiusa, applico", flush=True)
    elif app_in_esecuzione():
        print("  ATTENZIONE: l'app e' in esecuzione e puo' riscrivere i suoi file.")
        print("  Per una correzione che regge, usa --attendi.")

    stampo = time.strftime("%Y%m%d-%H%M%S")
    n = applica(vecchio, nuovo, stampo)
    print(f"  {n} file corretti, backup con suffisso .bak-{stampo}")

    resti = [f.name for f in file_sessione() + [CONFIG, WORKTREES]
             if f.is_file() and ".bak-" not in f.name and vecchio in f.read_text()]
    print(f"  file ancora agganciati al vecchio percorso: {len(resti)}")
    for r in resti:
        print(f"    {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
