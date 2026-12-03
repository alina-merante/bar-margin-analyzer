# Acceptance Test - BarManager
Test di accettazione eseguiti tramite interfaccia grafica, su un database isolato.

## Scenari disponibili

- `AT-001-login.md`: Accesso a BarManager.
- `AT-002-storico.md`: Storico delle chiusure.
- `AT-003-annullamento.md`: Annullamento di una chiusura.
- `AT-004-kpi.md`: Aggiornamento KPI.
- `AT-005-permessi.md`: Controllo dei permessi.
- `AT-006-isolamento-bar.md`: Isolamento tra bar.
- `AT-007-login-logout-navigation.md`: Login, logout, CSRF e navigazione.

## Stati dei test

- NOT RUN: non eseguito.
- PASS: superato.
- FAIL: fallito.
- BLOCKED: non eseguibile.

I test devono essere eseguiti esclusivamente su ambienti isolati.

## Ultima regressione — 25 novembre 2026

| Suite | Superati | Falliti |
| --- | ---: | ---: |
| Frontend | 236 | 0 |
| Autenticazione Playwright | 16 | 0 |
| Chiusure di cassa Playwright | 10 | 0 |
| Permessi, isolamento e interfaccia Playwright | 24 | 0 |
| Totale | 286 | 0 |

Build frontend completata con successo.

### Copertura aggiuntiva AT-UI

- AT-UI.01: identità amministratore globale.
- AT-UI.02: identità proprietario.
- AT-UI.03: identità dipendente.
- AT-UI.04: apertura e chiusura del selettore bar.
- AT-UI.05: accessibilità da tastiera.
- AT-UI.06: chiusura cliccando all'esterno.

Tutti i sei scenari sono stati superati.

### Ripristino ambiente

Le chiusure sintetiche annullate durante i test sono
state ripristinate correttamente.

Ricavi attesi di novembre: 2255,00 euro.

### Copertura funzionale fatture da implementare

La suite dedicata alle fatture dovrà verificare:

- Selezione del mese.
- Filtri per stato, categoria e fornitore.
- Aggiornamento dinamico dei contatori.
- Combinazione e persistenza dei filtri.
- Paginazione e ripristino della pagina.
- Gestione degli arretrati.
- Coerenza dei KPI mensili.
- Visualizzazione responsive delle azioni.
- Fatture pagate, non pagate e parzialmente pagate.
- Protezione dall'eliminazione con pagamenti associati.

Stato: NOT RUN.
Implementazione prevista in un branch dedicato.

### Verifiche ancora aperte

- Revisione responsive complessiva.
- Verifica su dispositivi fisici.
- Controllo integrale dei testi dell'interfaccia in italiano.
- Validazione OCR su documenti reali eterogenei.

Il risultato di questa regressione non costituisce
una nuova esecuzione completa della suite backend.

## Checkpoint audit chiusure - 02/12/2026

Verifiche manuali effettuate nell'ambiente PWA isolato:
- Revisione, verifica e annullamento della verifica.
- Scarto e ripristino delle chiusure.
- Approvazione e annullamento delle chiusure contabilizzate.
- Storico, filtri, contatori e paginazione.
- Visualizzazione dei documenti originali e zoom delle immagini.
- Layout desktop, tablet e smartphone simulati.
- Corrispondenza tra ricavi della dashboard e database.

Aggiunti 19 casi di regressione backend, di cui 13 dedicati
alla sicurezza HTTP, oltre a 2 nuovi test frontend.

La generazione permanente dei file originali delle fixture,
le verifiche su dispositivi fisici e l'estensione delle suite
Playwright rimangono attivita da completare.

I report locali, gli archivi di audit e i backup non devono
essere inclusi automaticamente nei commit.

### Checkpoint UI Fatture e Caricamenti

Verifiche grafiche preliminari effettuate tramite browser e simulatori.

Verifiche ancora da completare:
- Anteprima fatture con allegati PDF e immagini.
- Associazione e rimozione effettiva dei pagamenti.
- Eliminazione documenti e fatture con verifica dei permessi.
- Paginazione e filtri dello storico dei caricamenti.
- Accessibilita da tastiera e verifica su dispositivi fisici.
- Redesign ibrido della pagina Caricamenti.

Il checkpoint non costituisce accettazione funzionale completa.
