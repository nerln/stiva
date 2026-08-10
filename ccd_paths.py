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
    r = subprocess.run(
        ["pgrep", "-f", "Claude.app/Contents/MacOS/Claude"],
        capture_output=True, text=True,
    )
    return bool(r.stdout.strip())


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


def main() -> int:
    argv = sys.argv[1:]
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
