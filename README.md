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

## Android

- **Da PC via ADB** (consigliato): abilita *Debug USB* sul telefono, installa [platform-tools](https://developer.android.com/tools/releases/platform-tools) e collega il cavo.
  `cleanfinder --android` (CLI; opzionale il seriale; i `paths` sono percorsi sul telefono, es. `/sdcard/Download`) oppure il pulsante *Android (ADB)* nella GUI. Stesse categorie, punteggio, esclusioni, quarantena e `--undo`; la quarantena sta sul telefono in `/sdcard/.cleanfinder_quarantine` (il giornale sul PC), quindi lo spazio si libera solo con `--purge`/scadenza o con `--mode permanent`.
  Si tocca solo l'archivio condiviso (`/sdcard`, `/storage/emulated`); il cestino di sistema non esiste su Android.
- **Sul telefono con Termux**: `pkg install python`, `termux-setup-storage`, poi `pip install .` e `cleanfinder` (CLI, senza GUI): Download, DCIM/.thumbnails, Pictures, Movies, Documents sono aggiunti ai percorsi predefiniti.
- Limiti: la cronologia "ultimo utilizzo" dell'app non è disponibile su Android (si usa la data di modifica); i dati privati delle app (`/data`, `Android/data` su Android 11+) non sono accessibili senza root.

## Storage remoti (cloud, NAS) e uso aziendale

- **NAS / share di rete montati** (SMB/NFS, unità `Z:`, `\\\\server\\share`): basta passarli come cartelle normali, tutto funziona come in locale.
- **Cloud e protocolli remoti** tramite [rclone](https://rclone.org) (S3, Azure Blob, Google Drive, OneDrive, SharePoint, Dropbox, SFTP, SMB, WebDAV…): configura il remote con `rclone config`, poi
  `cleanfinder --remote nas:condiviso/progetti --html report.html`.
  I duplicati si trovano con gli hash calcolati dal server (nulla viene scaricato). Cancellazione = spostamento lato server in `.cleanfinder_quarantine/` dentro il remote scansionato (annullabile con `--undo`); `--mode permanent` elimina davvero. Solo i percorsi sotto il remote scansionato sono modificabili.
- **Audit log** append-only in `~/.cleanfinder/audit.jsonl` (utente, host, backend, azione, percorso, esito); `cleanfinder --audit 100` lo mostra. La cartella si cambia con `CLEANFINDER_HOME`.
- **Sola lettura**: `--read-only` oppure `CLEANFINDER_READONLY=1` (impostabile da policy/GPO/MDM): analisi e report sì, ma cancellazioni, ripristini e purge sono bloccati anche a livello di libreria.
- Prossimo passo previsto: modalità agent che invia report e audit a un server centrale (i report `--json` e l'audit JSONL sono già il formato di scambio).
