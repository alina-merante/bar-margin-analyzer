# AT-BANK-PDF-SOFT-DELETE-01

## Obiettivo

Verificare la cancellazione logica di un estratto conto PDF,
la conservazione dei movimenti bancari e il ricaricamento
dello stesso documento senza duplicazioni.

## Ambiente obbligatorio

- Frontend: 127.0.0.1:5175
- Backend: 127.0.0.1:8002
- PostgreSQL: 127.0.0.1:55439
- Database: bank_ui_test
- Revisione Alembic: 20261216_0020
- Bar: Bar Demo Bank PDF, ID 1

## Prerequisiti

Backend aggiornato, frontend attivo, Chromium Playwright,
Node.js, pdf-lib, ambiente Python backend.

Credenziali tramite BMA_BANK_TEST_EMAIL e
BMA_BANK_TEST_PASSWORD.

## Esecuzione

Dalla directory frontend:

    npx playwright test --config playwright.bank.config.js

## Verifiche

1. Importazione iniziale di due movimenti sintetici.
2. Cancellazione tramite interfaccia grafica.
3. Documento nascosto anche dopo aggiornamento pagina.
4. Movimenti invariati, inclusi ID e collegamenti.
5. Metadati di cancellazione conservati.
6. Ricaricamento con nuovo documento e zero movimenti.
7. Riferimento interno alla precedente acquisizione.
8. Anteprima del nuovo PDF.
9. Rifiuto del duplicato ancora attivo.

## Isolamento

Ogni esecuzione genera un PDF con identificativo casuale.
Non modifica né elimina i documenti preesistenti.

Le interrogazioni dirette al database sono in sola lettura.
Le operazioni applicative avvengono tramite browser.

I dati sintetici rimangono nel database isolato per audit.
Non eseguire contemporaneamente altre operazioni sul bar test.

## Report

acceptance-tests/reports/bank-import/soft-delete/

Contiene report HTML, JSON, PDF sintetico e screenshot.

## Stato

PASS — 2026-12-16: 1 test superato (12,5 secondi).
