---
name: roadmap-alignment
description: Verifica la coerenza tra roadmap, issue, branch e pull request di HoarderFinder e ordina gli sviluppi in base ai prerequisiti. Usala prima di pianificare sviluppi e quando si controlla se lavoro già completato è realmente arrivato sul branch principale.
---

# Verifica coerenza roadmap

Questa verifica è consultiva e non modifica repository, issue, PR o impostazioni. Eseguila quando viene richiesta o quando si pianifica lavoro dipendente dalla roadmap; non è un controllo continuo automatico.

## 1. Rileva integrazioni e dipendenze

Nel repository, con `gh` autenticato e Python 3.9 o superiore, esegui:

```text
python .github/skills/roadmap-alignment/scripts/check_integration.py
```

Il comando restituisce JSON: repository, branch predefinito e suo SHA rilevato, PR aperte verso branch diversi dal predefinito, e PR già fuse verso branch intermedi. Per queste ultime confronta il commit di merge con lo SHA del branch predefinito tramite GitHub. Segnala esplicitamente errori, confronti impossibili e aggiornamenti del branch durante il controllo. Non ignorare risultati `unknown` né trasformarli in conferme.

Un valore `not_proven` indica soltanto che il commit non è antenato del branch predefinito: squash, rebase o cherry-pick possono aver già integrato il contenuto. Confronta diff, commit e comportamento prima di dichiarare mancante una funzionalità. Anche `integrated_by_ancestry` non dimostra che una funzionalità sia ancora presente o corretta: può essere stata modificata o rimossa in seguito.

Per una PR aperta verso un branch intermedio, controlla se esiste una PR aperta che porti quel branch verso il branch predefinito. Il campo `open_bridges` è un indizio, non prova che la PR finale contenga o integrerà tutte le modifiche: verifica anche la cronologia e le dipendenze. Considera non tracciata una dipendenza senza un percorso di integrazione verificabile. Le PR chiuse senza merge non sono considerate lavoro integrato.

## 2. Confronta roadmap, issue e codice

1. Leggi `ROADMAP.md`, identifica fase, milestone e voci pertinenti al lavoro richiesto. Indica se il testo è ambiguo o non aggiornato.
2. Usa `gh issue list --state all --limit 1000` e le PR pertinenti per trovare lavori aperti, chiusi, parziali e duplicati. Se il limite viene raggiunto o l'accesso è incompleto, dichiaralo e amplia la ricerca con filtri o paginazione. Una issue chiusa o una PR fusa su un branch intermedio non dimostra che i criteri siano soddisfatti sul branch predefinito.
3. Verifica codice e test effettivamente presenti nel branch predefinito, non solo nel worktree corrente. Se necessario usa `git fetch` del branch predefinito e letture tramite `git show`, senza cambiare checkout né modificare il lavoro corrente. Confronta il comportamento con i criteri della roadmap e documenta ciò che non riesci a verificare.
4. Evidenzia dipendenze tra PR, branch intermedi senza integrazione finale, funzionalità potenzialmente già implementate e roadmap/issue incoerenti. Non dichiarare duplicati o regressioni senza evidenza.

## 3. Ordina gli sviluppi per dipendenze

1. Per ogni attività rilevante individua i prerequisiti tecnici e funzionali effettivi, non soltanto l'ordine delle fasi nella roadmap. Usa codice su branch predefinito, criteri delle issue, PR e test come evidenza; specifica quali prerequisiti sono soddisfatti, incompleti o non verificati.
2. Costruisci le dipendenze tra attività: indica cosa sblocca ciascun prerequisito e perché è necessario. Un refactoring del core condiviso va prima delle parti di server o GUI che lo richiedono realmente, se non è già disponibile e verificato. Non bloccare l'intero server o l'intera GUI per dipendenze che riguardano solo una funzionalità.
3. Proponi un ordine eseguibile: prima i prerequisiti ancora mancanti, poi le attività sbloccate. Distingui lavori indipendenti eseguibili in parallelo e attività bloccate; identifica eventuali cicli e la verifica o decisione necessaria per risolverli. Non inventare dipendenze: separa quelle accertate da ipotesi o preferenze architetturali.
4. Tra attività senza vincoli reciproci considera valore, rischio, urgenza e costo, spiegando i compromessi. Problemi urgenti o di sicurezza possono avere priorità anche se non seguono l'ordine generale; non introdurre refactoring non necessari.

## 4. Riporta e previeni

Riferisci in italiano:

- **Perimetro e aggiornamento:** repository, branch predefinito, SHA e limiti del controllo.
- **Stato:** lavoro integrato, non ancora dimostrato su branch predefinito, in corso e non verificabile, con link a PR/issue e prove. Distingui differenze effettive da semplici divergenze di cronologia.
- **Roadmap:** voci coerenti, obsolete o incerte, con criteri mancanti e riferimenti.
- **Ordine consigliato:** elenco numerato delle attività concrete con prerequisiti, stato, motivazione, cosa sbloccano e riferimenti alle evidenze. Indica quali possono procedere in parallelo, quali sono bloccate o incerte e quale verifica o decisione le sbloccherebbe.
- **Prossima azione:** per ciascuna divergenza, suggerisci verifica, integrazione o aggiornamento; specifica dipendenze e rischi. Non proporre di reimplementare prima di controllare l'esistente.

Per nuovi sviluppi raccomanda branch dal branch predefinito aggiornato e PR verso di esso. Se servono PR dipendenti, traccia esplicitamente una PR finale verso il branch predefinito e verifica l'integrazione a ogni passaggio. Una voce è completata solo quando i criteri sono verificati sul branch predefinito e i riferimenti a PR e issue sono coerenti. Proponi eventuali modifiche a CI, protezioni, roadmap o issue separatamente: non applicarle senza autorizzazione.
