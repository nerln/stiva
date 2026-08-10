#!/usr/bin/env python3
"""Fa seguire le sessioni di Claude Code a una cartella che si e' spostata.

Claude Code archivia la cronologia in ~/.claude/projects/<percorso-slugificato>/,
e tiene una mappa per percorso assoluto in ~/.claude.json. Se sposti la cartella
di lavoro, le sessioni restano orfane: esistono ancora ma non le trova piu'
nessuno, perche' nessuno aprira' mai piu' una sessione dal vecchio percorso.

Questo le riaggancia alla nuova posizione.

Cosa tocca e cosa no:
  - copia la cartella delle sessioni sotto la slug nuova, lasciando intatta la vecchia
  - dentro le trascrizioni riscrive SOLO il campo di primo livello `cwd`, che e'
    quello che Claude Code usa per riprendere
  - non tocca il contenuto dei messaggi: quella e' cronologia, e riscriverla
    sarebbe falsificare cosa e' successo davvero
  - aggiorna la chiave in ~/.claude.json, con backup accanto

Uso:
    python3 claude_workspace.py <vecchio-percorso> <nuovo-percorso> [--esegui]
    python3 claude_workspace.py --orfane          # elenca le cartelle senza casa
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

PROGETTI = Path.home() / ".claude" / "projects"
CONFIG = Path.home() / ".claude.json"


def slug(percorso: str | Path) -> str:
    """Il nome di cartella che Claude Code usa per un percorso di lavoro.

    Regola dedotta e verificata sui percorsi gia' presenti sulla macchina:
    ogni carattere che non sia lettera, cifra o trattino diventa un trattino.
    Cosi' '/Users/x/Il mio Drive/MONTAGGIO_VIDEO' diventa
    '-Users-x-Il-mio-Drive-MONTAGGIO-VIDEO'.
    """
    return re.sub(r"[^A-Za-z0-9-]", "-", str(percorso))


def verifica_regola() -> tuple[int, int]:
    """Controlla la regola di slug contro le cartelle vere. (giusti, totali)"""
    if not CONFIG.exists():
        return (0, 0)
    try:
        percorsi = list(json.load(open(CONFIG)).get("projects", {}))
    except Exception:
        return (0, 0)
    giusti = sum(1 for p in percorsi if (PROGETTI / slug(p)).is_dir())
    return giusti, len(percorsi)


def riscrivi_cwd(file_jsonl: Path, vecchio: str, nuovo: str) -> int:
    """Sostituisce il solo campo cwd. Torna quante righe ha cambiato."""
    righe_nuove = []
    cambiate = 0
    with open(file_jsonl, encoding="utf-8") as f:
        for riga in f:
            spoglia = riga.strip()
            if not spoglia:
                righe_nuove.append(riga)
                continue
            try:
                d = json.loads(spoglia)
            except json.JSONDecodeError:
                righe_nuove.append(riga)  # riga illeggibile: la lascio com'e'
                continue
            if isinstance(d, dict) and d.get("cwd") == vecchio:
                d["cwd"] = nuovo
                cambiate += 1
                righe_nuove.append(json.dumps(d, ensure_ascii=False) + "\n")
            elif isinstance(d, dict) and isinstance(d.get("cwd"), str) \
                    and d["cwd"].startswith(vecchio + os.sep):
                d["cwd"] = nuovo + d["cwd"][len(vecchio):]
                cambiate += 1
                righe_nuove.append(json.dumps(d, ensure_ascii=False) + "\n")
            else:
                righe_nuove.append(riga)
    if cambiate:
        file_jsonl.write_text("".join(righe_nuove), encoding="utf-8")
    return cambiate


def aggiorna_config(vecchio: str, nuovo: str) -> bool:
    """Sposta la chiave del progetto in ~/.claude.json. Torna True se ha cambiato."""
    if not CONFIG.exists():
        return False
    try:
        dati = json.load(open(CONFIG))
    except Exception:
        return False
    progetti = dati.get("projects")
    if not isinstance(progetti, dict) or vecchio not in progetti:
        return False
    shutil.copy(CONFIG, CONFIG.with_suffix(f".json.bak-{time.strftime('%Y%m%d-%H%M%S')}"))
    progetti[nuovo] = progetti.pop(vecchio)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dati, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG)
    return True


def migra(vecchio: str, nuovo: str, applica: bool = False) -> dict:
    """Riaggancia le sessioni del vecchio percorso alla nuova posizione."""
    vecchio = os.path.abspath(os.path.expanduser(vecchio))
    nuovo = os.path.abspath(os.path.expanduser(nuovo))
    sorgente = PROGETTI / slug(vecchio)
    destinazione = PROGETTI / slug(nuovo)

    esito = {
        "vecchio": vecchio,
        "nuovo": nuovo,
        "cartella_sessioni": str(sorgente),
        "nuova_cartella": str(destinazione),
        "sessioni": 0,
        "righe_cwd": 0,
        "config": False,
        "stato": "",
    }

    if not sorgente.is_dir():
        esito["stato"] = "nessuna sessione da spostare"
        return esito

    esito["sessioni"] = len(list(sorgente.glob("*.jsonl")))

    if destinazione.exists():
        esito["stato"] = "la destinazione esiste gia', non tocco niente"
        return esito

    if not applica:
        esito["stato"] = "prova: copierei le sessioni e riscriverei il campo cwd"
        return esito

    shutil.copytree(sorgente, destinazione)
    totale = 0
    for f in destinazione.glob("*.jsonl"):
        totale += riscrivi_cwd(f, vecchio, nuovo)
    esito["righe_cwd"] = totale
    esito["config"] = aggiorna_config(vecchio, nuovo)
    esito["stato"] = "fatto, la cartella vecchia resta al suo posto come rete"
    return esito


def orfane() -> list[tuple[Path, str, int]]:
    """Cartelle di sessioni il cui percorso di lavoro non esiste piu'."""
    fuori = []
    if not PROGETTI.is_dir():
        return fuori
    percorsi_noti = {}
    if CONFIG.exists():
        try:
            percorsi_noti = {slug(p): p for p in json.load(open(CONFIG)).get("projects", {})}
        except Exception:
            pass
    for d in sorted(PROGETTI.iterdir()):
        if not d.is_dir():
            continue
        vero = percorsi_noti.get(d.name)
        if vero is None:
            # ricostruzione approssimata: utile solo per segnalare, non per agire
            vero = "/" + d.name[1:].replace("-", "/")
            if Path(vero).exists():
                continue
            # senza il percorso vero non posso dire con certezza che sia orfana
            sessioni = len(list(d.glob("*.jsonl")))
            if sessioni:
                fuori.append((d, "percorso non registrato", sessioni))
            continue
        if not Path(vero).exists():
            fuori.append((d, vero, len(list(d.glob("*.jsonl")))))
    return fuori


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    giusti, totali = verifica_regola()
    if totali:
        print(f"  regola di slug verificata su {giusti}/{totali} percorsi noti")

    if "--orfane" in argv:
        elenco = orfane()
        if not elenco:
            print("  nessuna cartella di sessioni orfana")
            return 0
        print(f"  {len(elenco)} cartelle di sessioni senza casa:")
        for d, vero, n in elenco:
            print(f"    {n:>3} sessioni  {d.name}")
            print(f"                percorso sparito: {vero}")
        return 0

    applica = "--esegui" in argv
    posizionali = [a for a in argv if not a.startswith("--")]
    if len(posizionali) != 2:
        print(__doc__)
        return 1

    esito = migra(posizionali[0], posizionali[1], applica)
    print(f"  {esito['sessioni']} sessioni in {Path(esito['cartella_sessioni']).name}")
    print(f"  verso {Path(esito['nuova_cartella']).name}")
    if esito["righe_cwd"]:
        print(f"  campo cwd riscritto su {esito['righe_cwd']} righe")
    if esito["config"]:
        print("  chiave aggiornata in ~/.claude.json (backup accanto)")
    print(f"  {esito['stato']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
