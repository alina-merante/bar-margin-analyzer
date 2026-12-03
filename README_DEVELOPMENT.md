# Sviluppo e configurazione

## Avvio standard

    npm run dev:full

## GitHub Codespaces

    npm run dev:codespaces

Le migrazioni Alembic vengono applicate automaticamente
dalle procedure di avvio standard.

## Ambiente PWA isolato

    ./scripts/start-pwa-test.sh

- Backend: 127.0.0.1:8001
- Frontend: 127.0.0.1:5174
- Database: bar_margin_analyzer_pwa_test

Utilizzare esclusivamente configurazioni e credenziali
dedicate all'ambiente di test.

L'accesso remoto privato avviene tramite Tailscale.
Non esporre pubblicamente l'ambiente di test.

### Vincoli operativi per Agent e strumenti automatici

Prima di qualsiasi intervento leggere README.md,
README_DEVELOPMENT.md, README_ARCHITECTURE.md e,
quando pertinente, acceptance-tests/README.md.

- Verificare il branch attivo e l'ambiente richiesto.
- Ambiente standard: frontend 5173, backend 8000.
- Ambiente PWA isolato: frontend 5174, backend 8001.
- Non confondere i due ambienti.
- Utilizzare esclusivamente credenziali autorizzate.
- Non inventare credenziali di accesso.
- Non modificare porte, servizi, database o configurazioni
  senza autorizzazione esplicita.
- Non arrestare processi per risolvere problemi di accesso.
- Non aggirare autenticazione, CSRF o isolamento tenant.
- L'accesso Tailscale richiede un dispositivo autorizzato.
- Un errore di risoluzione MagicDNS dal Codespace non
  dimostra che l'applicazione sia indisponibile.
- Se l'ambiente non è accessibile, interrompere la verifica
  e documentare il blocco.
- Non dichiarare superato un test grafico senza avere
  effettivamente visualizzato l'interfaccia autenticata.
- Verificare sempre se la documentazione necessita
  aggiornamenti.
- Non creare report, commit, push o branch non richiesti.

## Test frontend

    npm --prefix frontend test
    npm --prefix frontend run build
    npm --prefix frontend run lint

## Clean bootstrap

    sh scripts/verify-clean-bootstrap.sh

## Test di accettazione

Consultare [la guida dedicata](acceptance-tests/README.md).

## Workflow Git

1. Creare un branch dedicato alla funzionalità.
2. Implementare le modifiche.
3. Aggiornare i test e la documentazione pertinente.
4. Verificare le regressioni.
5. Eseguire commit e push.
6. Integrare in main soltanto dopo la validazione.

## Pulizia del repository

Non versionare credenziali, backup locali, report
temporanei, archivi di analisi e artefatti dei test.

Conservare invece test automatici, fixture riutilizzabili
e documentazione tecnica pertinente.

## Interfaccia utente

Tutti i testi destinati agli utenti devono essere
in italiano, inclusi errori, conferme, avvisi,
autorizzazioni e messaggi di caricamento.

I log tecnici possono essere in inglese.

### Test PWA privato in Codespaces

Preparare **manualmente** PostgreSQL su `127.0.0.1:5432` con il database
esclusivo `bar_margin_analyzer_pwa_test`, le migrazioni e un utente applicativo.
Gli script non creano database né applicano migrazioni. Servono le dipendenze
backend e frontend già installate, MagicDNS e HTTPS abilitati nella tailnet.

Impostare `DATABASE_URL` nell'ambiente oppure creare il file locale ignorato
`scripts/.pwa-test.env`, leggibile solo dall'utente (`chmod 600`), contenente
una singola riga `DATABASE_URL=postgresql+psycopg2://.../bar_margin_analyzer_pwa_test`
senza virgolette. Usare credenziali proprie o `.pgpass`; codificare eventuali
caratteri speciali nell'URL. L'URL deve puntare a `localhost` o `127.0.0.1`
porta 5432 e non può contenere parametri. Non inserire segreti nei file
versionati. La variabile d'ambiente prevale sul file.

```bash
./scripts/start-pwa-test.sh
./scripts/stop-pwa-test.sh
```

Al primo avvio, aprire il link di autorizzazione Tailscale mostrato nel
terminale. Lo script usa un daemon userspace dedicato, stato persistente in
`~/.local/share/tailscale/barmanager-pwa-test` e Serve esclusivamente privato:
il link HTTPS indicato va aperto da un dispositivo autorizzato nella tailnet.
Se Tailscale non è installato, scarica i binari ufficiali 1.90.9 e ne verifica
il checksum SHA-256, senza privilegi amministrativi. Il daemon usa networking
userspace senza modificare il DNS del Codespace: il nome MagicDNS potrebbe non
risolversi nel terminale del Codespace anche quando funziona sulla tailnet.

Il backend ascolta solo su `127.0.0.1:8001`, Vite su `127.0.0.1:5174`;
i log privati e i PID sono in `~/.local/state/barmanager-pwa-test`. Gli upload
sono isolati in `$HOME/.local/share/barmanager-pwa-test/uploads`: se la directory esiste già,
deve appartenere all'utente e avere permessi `700`. Cookie Secure, controlli
CSRF e isolamento tenant restano attivi. L'arresto conserva database, upload e
stato Tailscale. Porte o socket già occupati da processi non gestiti producono
un errore: liberare i conflitti **manualmente**, solo dopo aver identificato
i processi, senza toccare i servizi principali.

## Migrazioni Alembic

Le migrazioni vengono applicate automaticamente prima dell'avvio dell'API:

- in Docker tramite `backend/docker-entrypoint.sh`;
- in Codespaces tramite `scripts/dev-codespaces.sh`.

Non è necessario eseguire una migrazione manuale durante l'avvio normale.

### Recupero automatico del processo Tailscale

All'avvio dell'ambiente PWA, se il socket Tailscale esiste ma il
file PID è mancante o non valido, lo script tenta di recuperare
il processo già attivo.

Il recupero è consentito soltanto quando viene identificato
un unico processo compatibile con la configurazione BarManager,
verificando proprietario, eseguibile, argomenti di avvio,
marcatore `BARMANAGER_PWA_PROCESS=tailscaled` e tempo di avvio.

Se le verifiche falliscono, l'avvio rimane bloccato per sicurezza.
Non vengono cancellati socket, stato Tailscale, database o upload.

La procedura è stata verificata anche con un test reale di
recupero del file PID mancante.

### Clean Bootstrap autenticato

Il workflow GitHub Actions `Clean Bootstrap` verifica le migrazioni
Alembic, l'avvio del backend, gli endpoint della dashboard e la build
del frontend in un ambiente PostgreSQL temporaneo.

Gli endpoint protetti sono verificati tramite
`scripts/verify-clean-bootstrap-auth.py`, che crea un utente e un bar
di test, effettua il login con protezione CSRF e controlla gli endpoint
con una sessione autenticata.

Lo script è riservato a GitHub Actions e verifica il nome e l'host del
database prima di creare dati temporanei. Non utilizza credenziali o
database dell'ambiente PWA.


## Audit chiusure di cassa - checkpoint 01/12/2026

Branch: `feature/responsive-ui`.

Interventi in corso:
- Restyling delle chiusure da verificare e dello storico.
- Formattazione italiana degli importi.
- Paginazione e adattamento PC, tablet e smartphone.
- Avviso e conferma per chiusure di un mese differente.
- Annullamento della verifica.
- Scarto con conferma e ripristino delle chiusure.
- Ripristino nello stato da verificare, senza approvazione automatica.
- Revisione del layout generale e dello scorrimento.

Verifiche ancora da completare:
- Contatori dello storico e accesso ai documenti originali.
- Verifica contabile dei KPI dopo scarto e ripristino.
- Test frontend e backend completi.
- Verifica responsive finale e consolidamento CSS.
- Aggiornamento finale della documentazione.

Per Chrome DevTools usare Fit to window o zoom adattato
quando il viewport simulato non entra nella finestra.
Verificare eventuali problemi di scroll anche su dispositivi reali.

Checkpoint intermedio: non pronto per il merge su main.

## Audit chiusure di cassa - checkpoint 02/12/2026

Branch: `feature/responsive-ui`.

Interventi completati:
- Revisione grafica delle chiusure e dello storico.
- Paginazione di 10 elementi e schede espandibili su smartphone.
- Contatori dello storico sincronizzati con i dati restituiti dalle API.
- Eliminazione delle richieste duplicate durante il cambio filtro.
- Visualizzatore condiviso dei documenti originali, con caricamento
  su richiesta, zoom e gestione degli URL blob.
- Apertura delle immagini dopo il completamento della decodifica.
- Correzione del layout tablet e smartphone.
- Consolidamento conservativo del CSS: 23 dichiarazioni ridondanti
  e una regola vuota eliminate.
- Verifica grafica conclusiva tramite Chrome DevTools.

Verifiche contabili nell'ambiente PWA di test:
- Novembre 2026: 61 chiusure contabilizzate, 7 annullate.
- Ricavi novembre: 168.114,02 euro.
- Importi annullati esclusi: 23.247,48 euro.
- Dicembre 2026: una chiusura approvata da 860,00 euro.
- Corrispondenza verificata tra dashboard e aggregazioni del database.

Test:
- Frontend: 238 test superati.
- Backend: 513 test superati nella suite completa precedente.
- Aggiunti 6 casi di regressione funzionale e 13 casi di sicurezza HTTP,
  tutti superati nelle rispettive suite mirate.
- Totale backend atteso nella prossima esecuzione completa: 532.
- Build frontend completata correttamente.

Attivita residue:
- Verifica finale delle suite e delle motivazioni dei test saltati.
- Verifica su dispositivi fisici e anteprima PDF.
- Generazione permanente dei documenti originali delle fixture.
- Approfondimento dei warning delle dipendenze backend.
- Ottimizzazione del bundle JavaScript.
- Riorganizzazione architetturale del CSS in una fase dedicata.
- Completamento dell'audit delle altre funzionalita applicative.

Il checkpoint non autorizza il merge su main.

### Checkpoint responsive - 3 dicembre 2026

Fatture:
- Schede e azioni uniformate tra gli stati di pagamento.
- Gestione centralizzata dei pagamenti e delle associazioni bancarie.
- Finestre di conferma associazione, rimozione ed eliminazione ridisegnate.
- Anteprima delle fatture senza allegato uniformata.

Caricamenti:
- Schede, testi, icone e azioni rivisti.
- Storico filtrato con paginazione di 10 documenti.
- Layout adattato a desktop, tablet e smartphone.

Checkpoint intermedio prima del redesign ibrido Premium + SaaS.
Restano da verificare le anteprime con allegati reali, i flussi
funzionali completi e il comportamento sui dispositivi fisici.
Consolidamento CSS e ottimizzazione bundle ancora da completare.

### Archivio documenti

L'archivio applica ricerca e filtri prima della paginazione
di 10 risultati.

Gli stati delle chiusure sono ricavati tramite document_id
dall'endpoint dello storico, utilizzando il client API
autenticato e rispettando i permessi di lettura e il bar attivo.

Le estensioni ammesse sono centralizzate nel frontend.
La validazione del contenuto e i controlli backend restano
indipendenti dalla selezione del file.
