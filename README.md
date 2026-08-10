# stiva

[Sito](https://nerln.github.io/stiva/) · [manuale per agenti](https://nerln.github.io/stiva/llms.txt)

Toglie peso da una cartella sincronizzata col cloud senza perdere niente, e senza
che tu debba ricordarti dove hai messo le cose.

Stivare vuol dire mettere il carico nella stiva: giù dal ponte, in ordine, e ritrovabile.

## Il problema

Hai 20 GB in Google Drive, il piano a pagamento sta per finire, e metà di quel peso
è roba che non apri da anni. La sposti su un disco esterno. Sei mesi dopo non ricordi
più su quale disco, né perché l'avevi spostata, e il file che cerchi non è più dove
lo cerchi.

## Cosa fa che gli altri non fanno

`rsync` e `rclone` fanno copia, verifica e cancellazione della sorgente meglio di
quanto potrei fare io, e `stiva` non prova a rifarli. Quello che aggiunge:

1. **Un piano dichiarativo** che leggi e approvi prima che parta. Con il motivo scritto accanto a ogni voce.
2. **Una briciola leggibile** lasciata dove stava il file: dice dove è finito, su quale disco, quanto pesa e perché.
3. **Un manifesto cumulativo** con `ritrova` e `ripristina`, così lo spostamento resta reversibile anche fra un anno.
4. **Un preflight** che conosce le trappole delle cartelle sincronizzate.
5. **Un cancello**: briciola e manifesto si scrivono prima della rimozione, mai dopo.

Sul punto 4, le cose che nessuno strumento sa e che qui sono cablate:

- I file di una cartella Drive possono essere **gusci solo-cloud**: hanno la dimensione
  vera e zero blocchi allocati. Leggerli scatena un download. `stiva ispeziona` ti dice
  quanti GB devi scaricare prima ancora di iniziare, e controlla che il disco locale li regga.
- I **nativi Google** (`.gdoc`, `.gsheet`, `.gslides`) sono puntatori senza contenuto e
  senza checksum. Non sono verificabili, quindi `stiva` si rifiuta di spostarli invece
  di spostarli male.
- **Cancellare non libera quota** finché il cestino non viene svuotato, e il cestino
  tiene tutto per 30 giorni. Te lo ricorda ogni volta.

## Installazione

```bash
git clone https://github.com/nerln/stiva.git
ln -s "$PWD/stiva/stiva.py" ~/.local/bin/stiva
```

Serve Python 3.11 o superiore. Nessuna dipendenza.

## Uso

```bash
# 1. guarda cosa pesa e proponi un piano
stiva piano ~/Drive --archivio /Volumes/SSD/Archivio --min 250MB --piu-vecchio-di 12m -o piano.toml

# 2. apri piano.toml, scrivi i motivi, togli le voci che vuoi tenere

# 3. preflight: non tocca niente, ti dice cosa scaricherà e quanto spazio serve
stiva ispeziona piano.toml

# 4. prova a vuoto (comportamento predefinito)
stiva esegui piano.toml

# 5. esegui davvero, con il token uscito dall'ispezione
stiva esegui piano.toml --esegui --token 2319a599aefabc5a

# più tardi
stiva stato
stiva ritrova "campagna 2019"
stiva ripristina "grosso.zip"
```

Il token è l'impronta del piano. Se il piano cambia dopo l'ispezione il token non vale
più e l'esecuzione si ferma. Serve a impedire che qualcuno, o un agente, modifichi il
piano e cancelli nella stessa mossa.

## Le sessioni di Claude Code seguono la cartella

Claude Code archivia la cronologia in `~/.claude/projects/<percorso-slugificato>/`.
Se sposti la cartella di lavoro, quelle sessioni restano orfane: esistono ancora,
ma non le apre piu' nessuno, perche' nessuno tornera' mai al vecchio percorso.

`stiva` se ne accorge da solo. Quando sposta una cartella che aveva sessioni,
le riaggancia alla nuova posizione e lo dice:

```
   verificato (153 file, 7.59 GB), rimosso, traccia scritta
   6 sessioni di Claude riagganciate, 4340 righe cwd riscritte
```

Riscrive **solo** il campo `cwd`, che e' quello che Claude Code usa per riprendere.
Il contenuto dei messaggi non si tocca, nemmeno quando cita il vecchio percorso:
quella e' cronologia, e riscriverla sarebbe falsificare cosa e' successo.
La cartella di sessioni vecchia resta al suo posto come rete.

Si puo' usare anche da solo, per spostamenti fatti a mano:

```bash
python3 claude_workspace.py --orfane
python3 claude_workspace.py /vecchio/percorso /nuovo/percorso --esegui
```

Per spegnerlo, nel piano: `sessioni_claude = false` fra i predefiniti.

### Due registri, non uno

Claude Code tiene la cronologia in due posti. Il CLI usa
`~/.claude/projects/<percorso-slugificato>/`. L'app desktop tiene un JSON per
sessione sotto `~/Library/Application Support/Claude/claude-code-sessions/`,
con dentro `cwd` e `originCwd`. Sistemare solo il primo non cambia la lista che
vedi nell'app: quelle sessioni restano a puntare al vuoto.

```bash
python3 ccd_paths.py --elenca                       # chi punta a una cartella sparita
python3 ccd_paths.py /vecchio /nuovo --esegui --attendi
```

`--attendi` aspetta che l'app sia chiusa prima di scrivere. Serve davvero:
mentre gira, l'app riscrive i suoi file dalla memoria e si riprende le tue
correzioni.

## Invarianti

Questi non si toccano. I collaudi esistono per difenderli.

- Non si cancella niente prima che la verifica sia passata.
- Se la verifica fallisce, l'originale resta e il comando esce diverso da zero.
- La traccia si scrive prima della rimozione. Se muore a metà resti con una briciola,
  una voce di manifesto e l'originale ancora al suo posto: uno stato riconoscibile.
- Rieseguire lo stesso piano non fa danni: quello che è già stato spostato si salta.
- La copia in archivio non viene mai toccata da `ripristina`.

## Collaudi

```bash
python3 test_stiva.py
```

18 collaudi, nessuna dipendenza esterna. Coprono il cancello del token, la prova a
vuoto, il rifiuto dei nativi Google, la briciola per file e per cartella,
l'idempotenza, e il caso in cui la copia fallisce e l'originale deve sopravvivere.

## Stato dell'arte, per onestà

Prima di scrivere questo ho cercato se esistesse già. Il più vicino è
[froster](https://github.com/dirkpetersen/froster): fa copia, verifica, cancellazione
condizionata, lascia un `Where-did-the-files-go.txt` e tiene un registro. Se il tuo
archivio può essere un bucket S3, usa froster e ignora questo progetto. `stiva` esiste
perché froster archivia solo su object storage, e a me serviva una cartella su un
disco esterno.

Altri visti e scartati: [ordne](https://github.com/ryanjdillon/ordne) (piano e verifica
blake3, nessuna briciola, fermo), HuskHoard (solo Linux, stub sparse invece di note
leggibili), la famiglia degli offloader video (copiano e verificano ma non cancellano
mai la sorgente, per cultura di mestiere).

## Cosa non fa

Non è un backup. Sposta, quindi dopo l'operazione il contenuto sta in un posto solo.
Per il materiale insostituibile serve una seconda copia, e `stiva` non te la fa: te lo
ricorda e basta.

Non è una sandbox. Se vuoi impedire a un agente di cancellare a mano dentro la cartella
protetta, serve un hook separato.

Zero dipendenze, Python 3.11 o superiore.
