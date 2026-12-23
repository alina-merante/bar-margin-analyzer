# BarManager — Architettura

BarManager importa dati POS e movimenti bancari, gestisce fatture e pagamenti,
e mette a disposizione analytics via API REST e interfaccia React.

## Stack

- Backend: FastAPI, SQLAlchemy, Alembic
- Database: PostgreSQL 16 in Docker
- Backend standard: container Docker
- Backend Codespaces: processo nativo in `backend/.venv`, Python 3.12
- Frontend: React, React Router e Vite, processo nativo con Node 20
- OCR: Tesseract con lingua italiana, Poppler, Pillow e `pdf2image`

## Runtime

In modalità standard, `npm run dev:full` avvia PostgreSQL e API in Docker e il
frontend nativamente con Vite.

In GitHub Codespaces, `npm run dev:codespaces` avvia PostgreSQL in Docker e
backend/frontend nativamente. Questa separazione è definita da
[`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json), che
configura Python 3.12, Node 20, Docker, OCR e il forwarding delle porte.

Le porte principali sono `5432` per PostgreSQL, `8000` per l'API e `5173` per
il frontend.

## Struttura reale

```text
backend/
  app/
    main.py
    database.py
    models/
      category_rule.py
      daily_cash_closure.py
      document.py
      expense_category.py
      invoice.py
      invoice_payment_link.py
      payment.py
      product.py
      sale_line.py
      transaction.py
    routers/
      analytics.py
      categories.py
      documents.py
      finance.py
      health.py
      imports.py
    services/
      ai_invoice_parser.py
  alembic/
  Dockerfile
  docker-entrypoint.sh

frontend/
  src/
    App.jsx
    App.css
    index.css
    components/Sidebar.jsx
    pages/
      DashboardPage.jsx
      InvoicesPage.jsx
      UploadPage.jsx

data/
  pos_*.csv
  bank_*.csv

.devcontainer/devcontainer.json
docker-compose.yml
docker-compose.clean-bootstrap.yml
scripts/dev-full.sh
scripts/dev-codespaces.sh
scripts/verify-clean-bootstrap.sh
```

## Core concepts

### Sales POS

- Sono memorizzate in `SaleLine`.
- I campi principali sono data, prodotto, quantità e totale.
- Sono importate tramite `/imports/pos-csv`.

### Movimenti bancari

- Sono memorizzati in `Transaction`.
- I campi principali sono data, descrizione, importo, controparte, categoria e
  `document_id`, FK nullable verso `Document.id`.
- Le regole sono applicate durante `/imports/bank-csv`.
- Formati supportati: `.csv`, `.xlsx` (openpyxl) e `.xls` (xlrd). Tutti
  richiedono le intestazioni `date`, `description` e `amount`; per Excel le
  intestazioni non distinguono maiuscole e minuscole, le colonne aggiuntive sono
  ignorate e i file con più fogli contenenti dati sono rifiutati. `date` è una
  data Excel nativa o testo `YYYY-MM-DD`; `amount` è un numero con al più due
  decimali, positivo o negativo.
- I file Excel non eseguono macro né formule: sono letti soltanto i valori
  salvati nel file e le formule senza valore, i valori di errore, i file
  corrotti e i file oltre 5 MB, 5000 righe di dati o 20000 righe del foglio sono
  rifiutati. defusedxml protegge openpyxl dalle espansioni di entità XML.
- Le dipendenze backend `openpyxl==3.1.5`, `xlrd==2.0.2` e `defusedxml==0.7.1`
  sono in `backend/requirements.txt`.
- Il file Excel originale è archiviato come documento `bank` con estensione e
  tipo `XLSX` o `XLS`; l'anteprima tabellare è fornita da
  `GET /documents/{document_id}/table-preview`.
- Quando la richiesta include il mese del documento, il file viene validato
  interamente prima di creare il documento. Document e nuove Transaction sono
  persistiti con un unico commit; in caso di errore il rollback non lascia
  Document, file archiviati o Transaction parziali.
- Il mese del documento è quello delle righe, se tutte appartengono allo
  stesso mese, altrimenti il mese richiesto.
- Il periodo originale dei documenti bancari è conservato nei campi nullable
  `period_start` e `period_end`, introdotti dalla migrazione Alembic
  `20261209_0018_add_document_period.py`.
- Il periodo è calcolato prima della deduplicazione, così l'archivio mostra
  le date originali anche quando alcuni o tutti i movimenti sono già presenti.
- Per i documenti preesistenti senza periodo memorizzato rimane disponibile
  il fallback basato sui movimenti associati.
- L'anteprima tabellare mostra tutte le righe del documento originale,
  comprese quelle escluse dall'importazione perché duplicate.
- I movimenti importati da CSV, XLS e XLSX utilizzano la stessa logica
  di riconciliazione bancaria, pagamento totale e parziale delle fatture.
- La deduplicazione confronta data, descrizione, importo e controparte; le righe
  già importate vengono saltate.
- L'import crea movimenti `Transaction`; non crea automaticamente `Payment` e
  non produce costi nel P&L.

#### Lettura degli estratti conto PDF (servizi backend, senza endpoint)

Sono disponibili soltanto i servizi di estrazione e interpretazione dei PDF
nativi; non sono ancora collegati ad API, interfaccia, archivio o database e
non registrano alcun movimento.

- `app/services/bank_pdf_text.py`: valida il PDF e, con `pdfinfo` e
  `pdftotext -bbox` e `pdfimages -list` (Poppler), restituisce le parole
  con coordinate per pagina. L'XML viene validato tramite defusedxml.
  Le pagine con testo insufficiente o superficie raster significativa
  (soglia euristica del 15%) sono segnate `needs_ocr`.
  L'OCR bancario non è ancora implementato.
  I processi sono avviati senza shell, su file temporanei privati,
  con timeout, limite di output e memoria virtuale tramite prlimit.
  Il testo dei documenti non viene scritto nei log.
- `app/services/bank_statement_parser.py`: interpreta le pagine
  (`PageContent`, indipendenti dalla sorgente del testo) in movimenti con
  importo `Decimal` con segno, pagina, coordinate, campi da verificare, righe non
  valide, saldi, quadratura e completezza. Non assume un layout unico, non
  corregge in silenzio i dati ambigui e non elimina i movimenti identici.
  Conserva le righe riconosciute come possibili movimenti non interpretabili.
  Segnala importi e date valuta ambigui, segni non verificabili, saldi
  contrastanti e associazioni incerte tra righe consecutive.
- `app/services/bank_statement_common.py`: `StatementLimits`, tipi ed errori
  condivisi. Limiti predefiniti: 20 MiB, 30 pagine, 5000 movimenti,
  300000 parole, 30 s, 32 MiB di output e 512 MiB di memoria virtuale
  per processo Poppler. Sono modificabili con le variabili
  `BANK_STATEMENT_MAX_PDF_BYTES`, `BANK_STATEMENT_MAX_PAGES`,
  `BANK_STATEMENT_MAX_TRANSACTIONS`, `BANK_STATEMENT_MAX_WORDS`,
  `BANK_STATEMENT_TOOL_TIMEOUT_SECONDS`, `BANK_STATEMENT_MAX_TOOL_OUTPUT_BYTES`
  `BANK_STATEMENT_MAX_TOOL_MEMORY_BYTES`
  e `BANK_STATEMENT_MIN_PAGE_TEXT_CHARS`.
  Il Dockerfile include util-linux per garantire la disponibilità di prlimit.
  Il limite per processo non sostituisce il futuro controllo della concorrenza.
- I test usano solo PDF sintetici generati con pdf-lib
  (`backend/tests/fixtures/bank_pdf/generate_pdfs.mjs`, richiede Node.js e
  `frontend/node_modules`): `test_bank_pdf_text.py` e
  `test_bank_statement_parser.py`, `test_bank_statement_review.py`
  e `test_bank_pdf_*_review.py`.
- Validazione fase 1: 161 test specifici superati; suite backend completa
  con 756 test superati e 5 skipped. Build Docker isolata riuscita
  e disponibilità di Poppler con prlimit verificata.
- Restano da implementare persistenza delle bozze, API, revisione manuale,
  OCR bancario e integrazione con la deduplicazione.
  La compatibilità con estratti conto reali deve ancora essere validata.

### Chiusure di cassa

Le chiusure sono caricate da `POST /documents/upload` con `section` `cash` o
`cash_closure`; i dati estratti via OCR/testo restano in revisione e sono
salvati in `DailyCashClosure` soltanto dopo approvazione esplicita.

Validazione, prima di scrivere file o record:

- l'API rifiuta con HTTP 422 documenti illeggibili o senza evidenze sufficienti;
- data, numero e totale mancanti o ambigui possono essere completati in
  revisione, ma sono obbligatori per l'approvazione;
- contanti ed elettronici non riconosciuti restano NULL, non zero;
- il totale scontrini è una lettura separata, non il totale complessivo;
  il numero di azzeramenti non è un identificativo di chiusura.

Prevenzione dei duplicati:

- controlli su hash del file e su data e numero nel bar attivo;
- vincoli univoci per bar sui documenti in revisione e sulle chiusure approvate.

Atomicità dell'import:

- `Document` e `CashClosureIntake` sono creati nella stessa transazione;
- se l'errore avviene durante la scrittura del file, la generazione delle
  preview, il flush o il commit, viene eseguito il rollback e vengono rimossi il
  file originale e le preview create da quel tentativo. Non resta quindi un
  `Document` senza intake né file orfani;
- il cleanup non riguarda upload già completati con successo.

Pipeline OCR (`app/services/document_ocr.py`, `cash_closure_parser.py`):
lettura della pagina intera (nessun ritaglio), correzione dell'orientamento,
PDF multipagina. Il parser raccoglie i candidati per ogni campo (etichetta,
vicinanza) e non sceglie mai il primo valore. Se restano campi ambigui,
malformati, mancanti o incoerenze aritmetiche parte una seconda lettura
(ritaglio storico, immagine binarizzata) confrontata campo per campo; i valori
in conflitto restano irrisolti. Altri metodi di pagamento (buoni pasto, ticket)
sono rilevati ma non contabilizzati.

Limiti noti: accuratezza non verificata su documenti reali di registratori
diversi (i test OCR usano immagini sintetiche); nessun raddrizzamento di
inclinazioni piccole; HEIC, CSV e XLSX non supportati per le chiusure; PDF con
più chiusure rifiutati come ambigui.

### Revisione e correzione chiusure (SAVE_FOR_REVIEW)

Tutte le chiusure riconosciute sono salvate con lo stato `SAVE_FOR_REVIEW`
nella tabella `cash_closure_intakes`. La revisione permette di controllare:

- Data ambigua (non è una data di calendario valida)
- Campi obbligatori mancanti (numero, totale)
- Importi incoerenti (totale ≠ contanti + carta)
- Campi irrisolti (testo ambiguo, multipli candidati)

L'interfaccia visualizza:

- Anteprima dell'immagine originale
- Sei campi editabili (data, numero, totale, contanti, carta, scontrini)
- Pulsanti per approvare (collegare a `DailyCashClosure`) o rifiutare

Dopo l'approvazione, i dati corretti vengono salvati in `DailyCashClosure` e
la riga di revisione è marcata come processata. Il numero di scontrini corretto
è conservato separatamente dal valore OCR originale.
L'approvazione richiede un proprietario del bar o un amministratore globale
con accesso al bar attivo. Il filtro mensile usa la data effettiva dell'intake;
la vista di tutte le chiusure include anche quelle prive di data. Salvare una
data corretta o rielaborata aggiorna `Document.month`; in assenza di data resta
il precedente mese archivistico. Non vengono modificati documenti già approvati.

### Storico documenti

La colonna DATA usa date in formato italiano `GG/MM/AAAA` e rappresenta la data
contabile disponibile per il documento:

- BANK: data della Transaction collegata; se le date sono diverse, intervallo
  dalla data minima alla massima.
- CASH: data della chiusura approvata oppure della revisione pendente collegata.
- Fatture: `Invoice.issue_date`.
- Altri documenti: `Document.created_at` come fallback.

Per documenti BANK legacy senza Transaction collegate, e documenti CASH senza
una data di chiusura disponibile, la visualizzazione usa `Document.created_at`
come fallback. Il filtro dei documenti CASH usa la data contabile disponibile,
anche se il mese archivistico di un record storico differisce; per le chiusure
senza data usa il mese archivistico. Fatture e documenti bancari conservano le
regole precedenti.

### Categorie e regole

Le categorie definiscono i tipi di spesa e le regole associano parole chiave
alle categorie durante l'importazione dei movimenti bancari.

### Fatture e pagamenti

Le fatture tracciano fornitore, scadenza, importi e stato. La riconciliazione
bancaria segue il flusso:

`Transaction → Payment → InvoicePaymentLink → Invoice`

- `Payment.transaction_id` è una FK nullable e UNIQUE verso `Transaction.id`;
  NULL mantiene possibili i Payment manuali e una Transaction può alimentare al
  massimo un Payment.
- `InvoicePaymentLink.payment_id` è UNIQUE: un Payment può essere collegato a
  una sola Invoice. Una Invoice può invece avere più Payment per i pagamenti
  parziali.
- `ON DELETE RESTRICT` impedisce di cancellare una Transaction già usata da un
  Payment. Le fatture con almeno un pagamento collegato non possono essere
  eliminate.
- Il sistema non trasforma automaticamente una Transaction in costo o
  pagamento. La ricerca candidati è read-only; l'utente deve confermare
  l'abbinamento.
- La riconciliazione confermata crea Payment e link in un'unica transazione,
  aggiorna lo stato della fattura e rifiuta Transaction positive, overpayment e
  riuso di movimenti o pagamenti.
- Il metodo viene derivato dai termini espliciti nella descrizione o nella
  controparte: SEPA, bonifico o transfer indicano `bank_transfer`; card/carta
  indica `card`. Per movimenti bancari non classificabili il fallback è
  `bank_transfer`.

Endpoint di riconciliazione:

- `GET /invoices/{invoice_id}/transaction-candidates`: propone candidati senza
  creare Payment o link;
- `POST /invoices/{invoice_id}/reconcile-transaction`: riconcilia il movimento
  indicato solo dopo la conferma dell'utente.

Un Payment manuale mantiene `transaction_id = NULL`, anche dopo essere stato
collegato a una fattura tramite il flusso manuale esistente.

#### Presentazione e filtri delle fatture

- La visualizzazione si adatta alla larghezza del
  contenitore: tabella oppure righe espandibili.
- Sono disponibili i filtri Tutte, Pagate, Da pagare,
  Scadute e Arretrati.
- I contatori degli stati tengono conto della categoria
  selezionata e della ricerca per fornitore.
- Il cambio di stato mantiene la categoria selezionata.
- Gli arretrati riguardano le fatture scadute e non
  saldate dei mesi precedenti dell'anno selezionato.
- La paginazione mostra fino a 10 fatture per pagina.
- I KPI economici mantengono il riferimento mensile,
  indipendentemente dal filtro categoria.
- Le azioni Visualizza, Abbina pagamento, Gestisci
  pagamenti ed Elimina rispettano le condizioni
  funzionali esistenti.

La validazione funzionale dedicata rimane da completare.

### Analytics

Endpoint principali:

- `/analytics/pnl`
- `/analytics/pnl/trend`
- `/analytics/pnl/ytd`
- `/analytics/overview`
- `/analytics/expenses-by-category`
- `/analytics/expenses-by-supplier`
- `/analytics/insights`

Le breakdown per categoria e fornitore, le sezioni corrispondenti dell'overview
e i relativi insight sono attualmente placeholder o incompleti nell'API. Gli
endpoint esistono, ma i risultati possono essere vuoti.

## Specifica dei costi

Il P&L include una fattura una sola volta, per `Invoice.total`, nel mese del
pagamento che completa il saldo. I pagamenti parziali non generano costi finché
la fattura resta pending. "Da pagare" somma i residui delle fatture pending.
Formule ed esempi sono in [DASHBOARD_CALCULATIONS.md](DASHBOARD_CALCULATIONS.md).

## Avvio e clean bootstrap

Usare `npm run dev:full` in modalità Docker standard oppure
`npm run dev:codespaces` in GitHub Codespaces. Le migrazioni Alembic vengono
applicate automaticamente prima dell'avvio dell'API.

Per verificare schema, endpoint e build frontend su risorse temporanee:

```bash
sh scripts/verify-clean-bootstrap.sh
```

API: `http://localhost:8000` e `http://localhost:8000/docs`.

## Rielaborazione delle chiusure OCR

In **Chiusure da verificare**, usare **Rielabora OCR** per rileggere il
documento originale di una chiusura ancora pendente. Confrontare i valori
attuali, comprese eventuali correzioni manuali, con la nuova lettura e confermare
solo se si desidera sostituirli. I valori precedenti restano nello storico della
scheda; la chiusura richiede comunque revisione e approvazione esplicita.
Salvare prima eventuali modifiche non ancora salvate. Il totale scontrini è
distinto dal totale complessivo e non lo sostituisce.
La vista predefinita mostra le chiusure con data nel mese selezionato; scegliere
**Tutte le chiusure pendenti** per vedere anche altri mesi e quelle senza data.
Una data salvata o rielaborata aggiorna il periodo del documento. Senza data
resta il mese archivistico precedente, non una data contabile inventata.
L'approvazione è riservata al proprietario del bar o a un amministratore
globale con accesso al bar attivo.

### Ripristino dei documenti originali mancanti

Quando il file originale di una chiusura di cassa già importata non è più
disponibile, è possibile ricaricare lo stesso documento tramite il normale
caricamento delle chiusure di cassa.

Il ripristino è consentito esclusivamente se:
- il documento appartiene al bar attualmente selezionato;
- esiste una precedente acquisizione con SHA-256 identico;
- il file originale è effettivamente mancante;
- l'utente dispone dei permessi necessari per il caricamento.

Il ripristino conserva il documento e la chiusura esistenti, senza creare
nuovi record o modificare importi, dati OCR e stato di approvazione.

I file esistenti non vengono sovrascritti. I duplicati normali continuano
a restituire HTTP 409.

Il ripristino utilizza la directory configurata tramite UPLOAD_BASE_PATH.
Per l'ambiente PWA isolato, gli upload sono conservati nella directory
persistente definita in scripts/pwa-test-common.sh.

Test dedicati:
backend/tests/test_missing_cash_document_recovery.py

### Avvisi per chiusure di cassa incomplete

Nella schermata di revisione OCR, BarManager mostra un avviso
riepilogativo quando mancano uno o più campi obbligatori:
data, numero della chiusura o totale complessivo.

L'avviso si aggiorna durante la compilazione e scompare quando
tutti i campi obbligatori sono valorizzati.

Un campo vuoto rappresenta un dato non noto ed è distinto da
un valore esplicito pari a zero. Il totale complessivo non viene
ricavato automaticamente dal totale degli scontrini.

La modifica riguarda esclusivamente l'interfaccia e non altera
i dati OCR salvati, i controlli del backend o le autorizzazioni
di approvazione.

Test dedicati:
`node --test frontend/tests/cashClosureIncomplete.test.js`

### Caricamento fotografie da tablet

- Le immagini fino a 20 MB vengono caricate normalmente.
- Le immagini superiori a 20 MB vengono inviate alla funzione
  di compressione automatica prima del caricamento.
- La compressione utilizza un obiettivo di 5 MB e una dimensione
  massima di 2000 pixel per lato.
- Se la compressione fallisce, viene mostrato un messaggio
  comprensibile e il caricamento viene interrotto.
- I PDF superiori a 20 MB vengono rifiutati con un messaggio
  che richiede di ridurne la dimensione.
- Le regole di caricamento sono coperte da test automatici.

La disponibilità della fotocamera fisica e il risultato della
compressione su uno specifico tablet richiedono una prova
sul dispositivo reale.

### Storico e annullamento delle chiusure di cassa

Nel branch `feature/granular-permissions` è disponibile una
pagina dedicata allo storico delle chiusure di cassa, raggiungibile
dalla navigazione dell'applicazione secondo i permessi previsti.

Lo storico permette di:
- consultare le chiusure approvate e annullate del mese selezionato;
- visualizzare data, numero, importi e documento associato;
- distinguere le chiusure approvate da quelle annullate;
- annullare una chiusura approvata quando il backend autorizza
  esplicitamente l'operazione tramite `can_annul`.

L'annullamento:
- è riservato al proprietario del bar e all'amministratrice globale
  autorizzata;
- richiede una motivazione non vuota;
- utilizza `POST /cash-closures/review/{id}/annul`;
- è protetto da autenticazione, CSRF e isolamento tra bar;
- conserva la chiusura e il documento originale;
- registra le informazioni di annullamento per la tracciabilità;
- esclude le chiusure annullate dai calcoli analytics pertinenti.

L'endpoint `GET /cash-closures/history?month=YYYY-MM`
restituisce lo storico del mese nel contesto del bar attivo.

Il frontend impedisce di utilizzare una conferma di annullamento
aperta per un bar differente. Durante il cambio bar o mese
non mostra dati del contesto precedente e ignora le risposte
tardive delle richieste precedenti.

In caso di errore di caricamento dello storico, viene mostrato
il pulsante **Riprova caricamento**, che ripete la lettura senza
modificare le chiusure.

Dopo un annullamento riuscito, lo storico viene aggiornato.
Un eventuale errore nel successivo aggiornamento della dashboard
non viene presentato come fallimento dell'annullamento.

La migrazione Alembic
`20261120_0017_add_cash_closure_annulment.py`
introduce i campi necessari alla tracciabilità.
Non applicare la migrazione al database originale senza
una verifica preventiva in ambiente di test e autorizzazione esplicita.

I test frontend sono in
`frontend/tests/cashClosureHistoryPage.test.mjs`
e coprono permessi, motivazione obbligatoria, cambio bar,
risposte tardive, aggiornamento dopo annullamento,
errori e tentativi di ricaricamento.

I test backend sono in
`backend/tests/test_cash_closure_annulment.py`.

### Bank import — Phase 2: occurrence-based deduplication

Bank transaction imports now preserve legitimate identical movements
by comparing incoming occurrences against existing transaction counts.

- Existing tenant-scoped transaction identity is preserved.
- Only occurrences exceeding the existing count are imported.
- Existing transactions and document associations remain unchanged.
- No database schema changes or migrations are required.
- Existing transaction rollback and tenant isolation are preserved.
- Concurrent API imports were tested using an isolated PostgreSQL 16 database.

Validation:
- Targeted regression: 141 passed.
- PostgreSQL concurrent import test: 1 passed.
- Full backend regression: 679 passed, 6 skipped.

Remaining limitations:
- Identical movements from different bank accounts or partially overlapping
  statements cannot always be distinguished using the current identity.
- Ambiguous matches require explicit human review in the future PDF/OCR workflow.
- The concurrent API test does not cover every possible transaction interleaving.

### Bank import — Phase 3: persistent drafts and review API

Implemented on the independent branch `feature/bank-pdf-ocr`.

- Persistent bank import drafts and editable review rows.
- Original PDF preservation and SHA-256 duplicate detection per tenant.
- Draft lifecycle: pending, confirmed, discarded; failed reserved.
- Explicit human confirmation before importing transactions.
- Version checks to prevent stale modifications.
- Preservation of original extracted values and soft-deleted rows.
- Duplicate candidate review with explicit forced-import decisions.
- Shared balance calculation service, independent of document format.
- Live reconciliation of opening balance, closing balance,
  debit/credit totals and running balances.
- Incomplete calculations are not exposed as definitive results.
- Balance mismatches require explicit acknowledgement and a mandatory
  reason, recorded with the authorizing user and timestamp.
- Original running-balance anomalies cannot be silently ignored
  when structural changes prevent recalculation.
- Missing declared balances do not prevent manual confirmation.
- Incomplete mandatory fields and required OCR block confirmation.
- Tenant isolation, granular permissions and CSRF protection.
- Protected original downloads and immediate permission revocation.
- Generic document deletion and direct CSV attachment cannot bypass
  the dedicated bank review workflow.
- Atomic confirmation and upload rollback, including file cleanup.

Migration:
`20261210_0019_add_bank_import_drafts.py`

The migration adds two tables without modifying existing tables.
Its downgrade is blocked when bank import drafts exist.

Validation (2026-12-11):
- Targeted regression: 165 passed.
- Full backend regression: 762 passed, 6 skipped.
- PostgreSQL 16 isolated migration upgrade: passed.
- Downgrade protection with persisted draft and row: passed.
- Data preservation after rejected downgrade: passed.

Remaining work and limitations:
- Frontend review workflow and responsive interface.
- Local OCR fallback for scanned PDFs and photographs.
- Validation against heterogeneous real bank statements.
- Running-balance verification may become unavailable after
  structural changes; direction inference remains heuristic.
- Extension of the shared balance service to CSV and Excel.
- Final integration with `feature/responsive-ui`, including
  reconciliation of the independent Alembic migration heads.
- End-to-end and final integrated regression testing.

The PWA database has not been migrated for this feature.


## Importazione vendite PLU

- Sorgenti: CSV, Excel, PDF nativi e documenti tramite OCR.
- Quantità: quattro decimali; ricavi: due decimali.
- Ricavi mancanti conservati come NULL.
- Ricavi pari a zero e negativi ammessi, anche per resi e storni.
- Formati ambigui e anomalie richiedono revisione.
- Nessuna deduplicazione automatica delle righe di vendita.
- Conservazione dei dati originali e dello snapshot estratto.
- Gestione delle sovrapposizioni e tracciabilità delle sostituzioni.
- Blocco bidirezionale delle sovrapposizioni fra vendite legacy e PLU.
- Conferma transazionale con controlli di versione, permessi e bar.
- Classifiche prodotti (`backend/app/services/product_rankings.py`), usate da
  `/analytics/top-products`, `/analytics/bottom-products` e `/analytics/overview`:
  - Fonti: `SaleLine` legacy del bar e `SalesImportLine` di sole importazioni
    PLU con stato `active` dello stesso bar. Ogni query filtra per `bar_id`.
  - Periodo: giorni del mese selezionato e periodi interamente contenuti nel mese.
    I periodi che attraversano il confine del mese sono esclusi e segnalati
    (`period_crosses_months`); non vengono ripartiti su giorni.
  - Sovrapposizione: le righe PLU con date coperte da vendite legacy sono escluse
    e segnalate (`plu_overlaps_legacy`); il legacy prevale.
  - Identità: `product_id`, poi codice PLU, infine nome normalizzato. Codici PLU
    distinti non vengono mai uniti per nome.
  - Aggregazione in `Decimal` (quantità a 4 decimali, ricavi a 2). Ricavi NULL
    restano NULL; se solo in parte noti, il totale è la somma dei noti e il
    prodotto è marcato `revenue_incomplete` (`revenue_incomplete`).
  - Classifica per ricavo esclude i prodotti senza ricavi noti; quella per
    quantità li include. Ricavi zero e negativi sono mantenuti.
  - `LIMIT 10` applicato dopo la combinazione delle due fonti, con ordinamento
    deterministico.
  - Metadati delle classifiche: `rank`, `identity`, `product_key`,
    `plu_code` e `revenue_incomplete`. La dashboard espone anche
    `product_ranking_warnings`. Il P&L non è coinvolto.

Parser, API di importazione, revisione, conferma e classifiche verificati
con test automatici, inclusa la concorrenza PostgreSQL isolata.
Restano da completare il frontend e gli acceptance test dedicati.
