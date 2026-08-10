# stiva, note per chi ci lavora

CLI che toglie peso da una cartella sincronizzata col cloud. Un file solo,
`stiva.py`, zero dipendenze, Python 3.11 o superiore per `tomllib`.

## Invarianti da non violare

Se un cambiamento rompe uno di questi, il cambiamento è sbagliato, non il collaudo.

1. **Mai cancellare prima della verifica.** La rimozione sta dopo il confronto di
   numero file e byte, dentro lo stesso ramo di codice. Non spostarla altrove.
2. **La traccia precede la rimozione.** Prima `annota()` e la briciola, poi
   `unlink`/`rmtree`. L'ordine inverso lascia buchi muti se il processo muore.
3. **Il token vincola il piano.** `impronta()` calcola l'hash su sorgente, archivio e
   coppie (percorso, motivo). Aggiungere campi al calcolo va bene, toglierne no.
4. **La prova a vuoto è il comportamento predefinito.** `--esegui` deve restare esplicito.
5. **`ripristina` non tocca la copia in archivio.**
6. **In `claude_workspace.py` si riscrive solo il campo `cwd`.** Il contenuto dei
   messaggi e' cronologia: riscriverlo per farlo combaciare col nuovo percorso
   sarebbe falsificare cosa e' successo. La cartella di sessioni originale non
   si cancella mai.

## Fatti misurati, non dedotti

- Su APFS, un file solo-cloud di Google Drive for Desktop ha `st_size` reale e
  `st_blocks == 0`. È così che `e_guscio()` li riconosce. Misurato su un mount vero:
  in una cartella lasciata sincronizzare da sola, la grande maggioranza dei file
  sopra i 20 MB risulta un guscio.
- `git status` dentro una cartella Drive si pianta sui gusci fino al timeout. Per
  questo i repository non stanno in Drive.
- I nativi Google pesano zero in locale e pesano davvero in quota, quindi spostarli
  non libera niente e li rompe. `NATIVI_GOOGLE` esiste per rifiutarli.
- Il cestino di Drive tiene la quota per 30 giorni. Nessun messaggio deve promettere
  spazio liberato senza dire che il cestino va svuotato.

## Perché non usa rclone

La ricerca sullo stato dell'arte diceva di appoggiarsi a `rclone` per copia e verifica,
e come motore avrebbe ragione. Non lo fa per una ragione pratica: rclone va installato
e configurato con un giro OAuth nel browser prima di poter toccare Google Drive, mentre
la copia con `shutil` funziona subito sul mount locale senza chiedere niente.
Se un giorno serve il remote API (che eliminerebbe il problema dei gusci e permetterebbe
`--drive-use-trash=false`), il punto di innesto è `copia_verificata()`: cambia lì e il
resto regge.

## Collaudi

`python3 test_stiva.py`, 18 casi. Il più importante è
`test_originale_resta_se_la_copia_e_sbagliata`: rende la destinazione non scrivibile e
pretende che l'originale sopravviva.
