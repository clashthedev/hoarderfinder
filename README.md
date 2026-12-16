# CleanFinder

App multipiattaforma (Windows, macOS, Linux; Python ≥ 3.9, nessuna dipendenza esterna) che analizza le cartelle, classifica i file cancellabili e permette di eliminarli davvero.

## Uso

```bash
pip install .
cleanfinder --gui                       # interfaccia grafica (Tk)
cleanfinder                             # report su Downloads, Desktop, Documents, .cache, temp
cleanfinder ~/Downloads --json          # report JSON
cleanfinder --delete safe               # cestino, solo elementi "safe", con conferma
cleanfinder --delete all --permanent -y # cancellazione definitiva, senza conferma
```

## Categorie

| Categoria | Sicurezza |
|---|---|
| File temporanei/backup (`.tmp`, `.bak`, `~`, `Thumbs.db`…) | safe |
| Log vecchi (>30 gg) | safe |
| Cache/temp non recenti | safe |
| Artefatti di build (`node_modules`, `__pycache__`…) | safe |
| Cartelle vuote | safe |
| Installer scaricati, download vecchi, file grandi, file vuoti, duplicati | review |

## Sicurezza

- Di default gli elementi vanno in **quarantena** (vedi sotto, annullabile); `--mode trash` usa il cestino del sistema, `--mode permanent`/`--permanent` cancella definitivamente.
- Le cartelle `.git`/`.hg`/`.svn` non vengono mai esaminate.
- Percorsi di sistema, la home e la radice sono protetti e non vengono mai cancellati.
- I link simbolici non vengono seguiti. Duplicati: si mantiene la copia più vecchia.
- Nulla viene cancellato senza conferma esplicita (o `-y`).

## Test

```bash
python -m unittest discover tests
```

## Report navigabile

- **GUI**: dopo l'analisi vedi l'albero raggruppato per *categoria* o per *cartella*, con dimensione, motivo e percorso completo. Ogni elemento (o gruppo) ha una casella: togli la spunta per **escluderlo** dall'eliminazione. Doppio clic o menu destro → apre la cartella contenitore. Il pulsante mostra quanti elementi/byte stai per cancellare. Di default sono selezionati solo gli elementi `safe`.
- **CLI**: `--exclude '*/progetto/*'` esclude per pattern, `-i` rivede un elemento alla volta prima di cancellare, `--html report.html` crea un report HTML navigabile.

## Privilegi di amministratore

- Per default l'app gira con i **permessi dell'utente**: gli elementi in cartelle non scrivibili vengono marcati 🔒 (nel report CLI/HTML/GUI) e, se la cancellazione fallisce per permessi, vengono elencati senza interrompere il resto.
- `--elevate` (CLI) o il pulsante *Riavvia come amministratore* (GUI) rilanciano l'app con UAC (Windows), prompt password (macOS, `osascript`) o `pkexec`/`sudo` (Linux).
- Anche da amministratore le cartelle di sistema (`/usr`, `C:\Windows`, `Program Files`…), la home e la radice restano **protette**. Con privilegi elevati sotto Linux/macOS il "cestino" è quello di root.

## Cosa lo rende diverso

- **Chi l'ha usato per ultimo e quando**: dalla cronologia del desktop (Linux `recently-used.xbel`, con l'app), file recenti (Windows), Spotlight (macOS); altrimenti atime/mtime.
- **Provenienza**: URL di download (Mark-of-the-Web su Windows, `kMDItemWhereFroms` su macOS, xattr su Linux) → "riscaricabile"; stato git → "ignorato" (si rigenera) o "versionato" (recuperabile).
- **Punteggio di cancellabilità 0-100 spiegato**: ogni elemento mostra *perché* (es. "mai usato da 24 mesi con VLC", "ignorato da git"). Un file usato da pochi giorni viene penalizzato.
- **Quarantena con annulla**, uguale su tutti i sistemi: `--undo-list`, `--undo ID|last`, `--purge` (gli elementi scadono dopo 30 giorni). Nella GUI: pulsante *Ripristina…*. Non sovrascrive mai file esistenti.
