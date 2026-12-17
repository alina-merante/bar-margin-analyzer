# Document viewer security and lifecycle

## Execution

From frontend/:

    npx playwright test --config playwright.security.config.js

Requires the isolated Vite frontend on port 5175.
No database credentials or bank imports are required.

## AT-PDF-SEC-01

Protected file context lifecycle:

- Independent API client contexts.
- Late responses from previous contexts.
- Object URL revocation on context changes.
- Document replacement.
- Closing during a pending download.
- Object URL revocation on unmount.

Latest result: PASS, 2026-12-16.

## AT-PDF-LIFE-01

PDF viewer errors and lifecycle:

- HTTP 404.
- Invalid PDF.
- Reopening after errors.
- Closing during download.
- Rapid pagination and zoom.
- Closing during PDF initialization.
- Final reopening.
- No remaining tracked object URLs.
- No unhandled browser exceptions.

Latest result: PASS, 2026-12-16.

## Limitations

The tests use real React components and PDF.js with simulated API clients.
They do not replace backend authorization tests.
Closing during initialization does not deterministically prove cancellation
during an active PDF rendering operation.

Reports: acceptance-tests/reports/document-viewer/security/
