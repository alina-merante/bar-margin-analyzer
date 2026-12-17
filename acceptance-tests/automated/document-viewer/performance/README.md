# AT-PDF-PERF-01 — Document viewer performance

## Environment

- Isolated frontend: http://127.0.0.1:5175
- Isolated backend: port 8002
- Isolated database: bank_ui_test
- Browser: Chromium
- Projects: desktop, tablet, smartphone

## Execution

From frontend/:

    export BMA_BANK_TEST_EMAIL="bank-ui@barmanager.test"
    read -rsp "Test password: " BMA_BANK_TEST_PASSWORD
    echo
    export BMA_BANK_TEST_PASSWORD
    npx playwright test --config playwright.performance.config.js

## Coverage

- Autonomous three-page PDF fixture.
- Cold opening and two subsequent openings.
- One protected PDF request per opening.
- Pagination without additional PDF downloads.
- Zoom and reset.
- Horizontal and vertical scrolling.
- Stable dialog dimensions.
- Opening, rendering, zoom and closing timings.

## Acceptance thresholds

- Opening: <= 300 ms.
- Cold rendering: <= 2000 ms.
- Warm rendering: <= 1000 ms.
- Zoom: <= 500 ms.
- Closing: <= 300 ms.
- Width and height variation: <= 2 px.
- PDF requests: exactly one per opening.

## Latest result

2026-12-16: PASS — 3/3 projects, 29.9 seconds.

## Limitations

Device profiles are simulated in Chromium.
Timing depends on the execution environment.
Synthetic documents and transactions remain in the isolated database.

Reports: acceptance-tests/reports/document-viewer/performance/
