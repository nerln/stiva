# stiva

> CLI che sposta file pesanti fuori da una cartella sincronizzata col cloud verso un archivio locale. Verifica la copia prima di rimuovere l'originale, lascia una nota leggibile dove stava il file, e tiene un manifesto per ritrovarlo o rimetterlo a posto anche mesi dopo.

Un file Python, zero dipendenze, serve Python 3.11 o superiore. GPL-3.0.
Codice: https://github.com/nerln/stiva

## Quando usarlo

Quando l'utente deve liberare spazio in Google Drive, Dropbox o OneDrive spostando roba su un disco esterno o un NAS, e vuole poter ritrovare quello che ha spostato.

Non usarlo come backup: sposta, quindi dopo l'operazione il contenuto sta in un posto solo.
Se la destinazione può essere un bucket S3, froster (https://github.com/dirkpetersen/froster) è più maturo.

## Sequenza obbligata

I comandi vanno usati in quest'ordine. Saltare `ispeziona` rende impossibile eseguire, perché `esegui --esegui` pretende il token che solo `ispeziona` emette.

1. `stiva piano <sorgente> --archivio <destinazione> [--min 250MB] [--piu-vecchio-di 12m] [-o piano.toml]`
   Scrive un piano TOML con una voce per file candidato, ognuna con dimensione e ultima modifica in commento.
   Non tocca niente.

2. Far compilare all'utente il campo `motivo` di ogni voce e togliere quelle da tenere.
   Il motivo finisce nella briciola e nel manifesto: è quello che rende comprensibile lo spostamento fra sei mesi.

3. `stiva ispeziona piano.toml`
   Preflight. Non tocca niente. Riporta: peso totale, quanti byte sono gusci solo-cloud da scaricare, spazio libero a destinazione, voci senza motivo, nativi Google rifiutati, percorsi inesistenti.
   Esce 0 e stampa `Token: <16 esadecimali>` se il piano è eseguibile. Esce 1 senza token se ci sono problemi.

4. `stiva esegui piano.toml`
   Prova a vuoto. È il comportamento predefinito e non sposta niente.

5. `stiva esegui piano.toml --esegui --token <token>`
   Esegue. Per ogni voce: copia, verifica, scrive briciola e manifesto, poi rimuove l'originale.
   Esce 2 se il token manca o non corrisponde. Esce 1 se almeno una verifica è fallita.

## Dopo

- `stiva stato` riassume cosa è stato spostato, quanto pesa, su quale disco.
- `stiva ritrova <pezzo di nome o di motivo>` dice dove è finito e se il disco è collegato adesso.
- `stiva ripristina <pezzo di nome>` rimette la voce al suo posto originale e toglie la briciola. Non tocca la copia in archivio.

## Cose da dire all'utente, non da nascondere

- Cancellare da un servizio sincronizzato non libera quota finché il cestino non viene svuotato a mano. Il cestino tiene tutto per trenta giorni. Lo spazio compare solo dopo.
- I file di cui l'utente non è proprietario non consumano la sua quota: spostarli non serve a niente.
- Dopo lo spostamento il contenuto esiste in una copia sola. Per il materiale insostituibile va fatta una seconda copia, e stiva non la fa.

## Il token, e perché esiste

`ispeziona` calcola l'impronta del piano su sorgente, archivio e coppie percorso-motivo. Se il piano cambia dopo l'ispezione, il token non vale più e l'esecuzione si ferma con codice 2.

Serve a impedire che il piano venga modificato e la cancellazione avvenga nella stessa mossa. Se stai lavorando al posto di una persona: non aggirarlo generando il token e rieseguendo senza farle rileggere il piano. Il punto del cancello è che un umano abbia letto la lista prima che qualcosa venga rimosso.

## Formato del piano

```toml
versione = 1
sorgente = "/percorso/della/cartella/sincronizzata"

[archivio]
radice = "/Volumes/SSD/Archivio"
etichetta = "SSD2TB"

[predefiniti]
verifica = "dimensione"   # oppure "sha256"
briciole = true

[[voce]]
percorso = "Personale/Backup/archivio-2019.zip"
motivo = "export del 2019, mai riaperto"
```

## Le sessioni di Claude Code seguono la cartella

Quando `esegui` sposta una cartella che aveva sessioni di Claude Code archiviate in `~/.claude/projects/`, stiva le riaggancia da solo alla nuova posizione: copia la cartella delle sessioni sotto la nuova slug, riscrive il solo campo `cwd` nelle trascrizioni, aggiorna la chiave in `~/.claude.json` e lascia intatta la cartella vecchia.

Riscrive solo `cwd`. Il contenuto dei messaggi resta com'era anche se cita il vecchio percorso: e' cronologia, non va falsificata.

Si disattiva con `sessioni_claude = false` fra i predefiniti del piano.

Per spostamenti fatti a mano, fuori da stiva:

```
python3 claude_workspace.py --orfane                      # elenca le cartelle senza casa
python3 claude_workspace.py /vecchio /nuovo --esegui      # riaggancia
```

## Codici di uscita

- 0 tutto bene
- 1 problemi nel preflight, oppure almeno una verifica fallita in esecuzione
- 2 token mancante o non valido

## Dove tiene lo stato

`~/.local/state/stiva/manifesto.jsonl`, append-only, una riga JSON per spostamento.
Si può cambiare con la variabile d'ambiente `STIVA_STATO`, utile nei collaudi.
