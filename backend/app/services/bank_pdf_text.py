"""Estrazione di testo e coordinate dai PDF nativi con Poppler (pdfinfo, pdftotext).

Il servizio non interpreta i movimenti: restituisce, pagina per pagina, le
parole con il loro riquadro e indica quali pagine non hanno testo leggibile
(scansioni) e richiedono quindi OCR, che non è implementato qui.

Sicurezza: i processi sono avviati senza shell e con argomenti separati, su un
file temporaneo privato che viene sempre eliminato; durata e quantità di output
sono limitate. Il testo del documento non viene mai scritto nei log.
"""

from __future__ import annotations

import math
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass, replace

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.services.bank_statement_common import (
    BankStatementError,
    PageContent,
    StatementLimits,
    Word,
    clean_text,
    get_default_limits,
    numero_in_lettere,
)

logger = logging.getLogger(__name__)

PDF_HEADER_WINDOW = 1024
STDERR_KEEP_BYTES = 64 * 1024
_READ_CHUNK = 64 * 1024

_PAGES_LINE = re.compile(r"^Pages:\s+(\d+)\s*$", re.MULTILINE)
_ENCRYPTED_LINE = re.compile(r"^Encrypted:\s+(yes|no)(.*)$", re.MULTILINE)


class BankPdfError(BankStatementError):
    pass


@dataclass(frozen=True)
class PdfTextExtraction:
    page_count: int
    pages: tuple[PageContent, ...]
    encrypted: bool = False

    @property
    def ocr_pages(self) -> tuple[int, ...]:
        return tuple(page.number for page in self.pages if page.needs_ocr)

    @property
    def requires_ocr(self) -> bool:
        return bool(self.ocr_pages)


@dataclass(frozen=True)
class _ToolResult:
    returncode: int
    stdout: bytes
    stderr: bytes


def _error(code: str, message: str, status_code: int = 422) -> BankPdfError:
    return BankPdfError(code, message, status_code)


def _find_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise _error(
            "strumento_non_disponibile",
            "La lettura dei PDF non è disponibile al momento. Riprova più tardi.",
            503,
        )
    return path


def _tool_environment() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "LC_ALL": "C"}


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run_tool(args: list[str], *, timeout: float, max_output: int,
              max_memory: int = 512 * 1024 * 1024) -> _ToolResult:
    """Esegue un processo senza shell con durata e output limitati."""
    limiter = shutil.which("prlimit")
    if limiter is None:
        raise _error(
            "strumento_non_disponibile",
            "La lettura sicura dei PDF non è disponibile al momento.",
            503,
        )

    command = [
        limiter,
        f"--as={max_memory}:{max_memory}",
        "--",
        *args,
    ]

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_tool_environment(),
            close_fds=True,
            start_new_session=True,
        )
    except OSError as exc:
        raise _error(
            "strumento_non_disponibile",
            "La lettura dei PDF non è disponibile al momento. Riprova più tardi.",
            503,
        ) from exc

    stdout = bytearray()
    stderr = bytearray()
    overflow = threading.Event()

    def pump_stdout() -> None:
        while chunk := process.stdout.read(_READ_CHUNK):
            if len(stdout) + len(chunk) > max_output:
                overflow.set()
                _kill_group(process)
                return
            stdout.extend(chunk)

    def pump_stderr() -> None:
        while chunk := process.stderr.read(_READ_CHUNK):
            room = STDERR_KEEP_BYTES - len(stderr)
            if room > 0:
                stderr.extend(chunk[:room])

    threads = [
        threading.Thread(target=pump_stdout, daemon=True),
        threading.Thread(target=pump_stderr, daemon=True),
    ]
    for thread in threads:
        thread.start()

    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(process)
        process.wait()
    finally:
        # Il gruppo viene terminato anche se restano processi figli con le pipe aperte.
        _kill_group(process)
        for thread in threads:
            thread.join(timeout=5)
        process.stdout.close()
        process.stderr.close()

    if timed_out:
        raise _error(
            "timeout",
            "La lettura del documento richiede troppo tempo. "
            "Prova con un file più piccolo o più semplice.",
        )
    if overflow.is_set():
        raise _error(
            "output_troppo_grande",
            "Il documento contiene troppi dati per essere letto. "
            "Prova a dividerlo in più file.",
        )
    return _ToolResult(process.returncode, bytes(stdout), bytes(stderr))


def validate_pdf_bytes(content: bytes, limits: StatementLimits | None = None) -> None:
    limits = limits or get_default_limits()
    if not isinstance(content, (bytes, bytearray)):
        raise _error("pdf_non_valido", "Il documento non è un PDF valido.")
    if not content:
        raise _error("pdf_vuoto", "Il documento è vuoto.")
    if len(content) > limits.max_pdf_bytes:
        limit_mb = max(1, limits.max_pdf_bytes // (1024 * 1024))
        raise _error(
            "pdf_troppo_grande",
            f"Il documento supera la dimensione massima di {limit_mb} MB. "
            "Riduci il file o dividilo in più parti.",
            413,
        )
    if b"%PDF-" not in bytes(content[:PDF_HEADER_WINDOW]):
        raise _error(
            "pdf_non_valido",
            "Il documento non è un PDF valido. Carica il PDF scaricato dalla tua banca.",
        )


def _protected_error() -> BankPdfError:
    return _error(
        "pdf_protetto",
        "Il documento è protetto da password. Scaricalo di nuovo senza protezione e riprova.",
    )


def _unreadable_error() -> BankPdfError:
    return _error(
        "pdf_non_leggibile",
        "Non è stato possibile leggere il PDF. Il file potrebbe essere danneggiato: "
        "scaricalo di nuovo dalla banca.",
    )


def _stderr_text(result: _ToolResult) -> str:
    return result.stderr.decode("utf-8", errors="replace").lower()


def _read_pdf_info(path: str, limits: StatementLimits) -> tuple[int, bool, bool]:
    """Restituisce (pagine, cifrato, copia del testo consentita)."""
    result = _run_tool(
        [_find_tool("pdfinfo"), path],
        timeout=limits.tool_timeout_seconds,
        max_memory=limits.max_tool_memory_bytes, max_output=limits.max_tool_output_bytes,
    )
    if result.returncode != 0:
        if "incorrect password" in _stderr_text(result):
            raise _protected_error()
        raise _unreadable_error()

    info = result.stdout.decode("utf-8", errors="replace")
    pages_match = _PAGES_LINE.search(info)
    if pages_match is None or int(pages_match.group(1)) < 1:
        raise _unreadable_error()

    encrypted_match = _ENCRYPTED_LINE.search(info)
    encrypted = bool(encrypted_match and encrypted_match.group(1) == "yes")
    copy_allowed = not (encrypted and "copy:no" in encrypted_match.group(2))
    return int(pages_match.group(1)), encrypted, copy_allowed


def _parse_bbox_output(
    output: str, expected_pages: int, limits: StatementLimits
) -> list[PageContent]:
    try:
        root = ElementTree.fromstring(
            output,
            forbid_entities=True,
            forbid_external=True,
        )
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise _unreadable_error() from exc

    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    def coordinate(element, name):
        try:
            value = float(element.attrib[name])
        except (KeyError, ValueError, OverflowError) as exc:
            raise _unreadable_error() from exc

        if not math.isfinite(value):
            raise _unreadable_error()

        return value

    if tag(root) == "page":
        page_elements = [root]
    elif tag(root) == "html":
        bodies = [e for e in root if tag(e) == "body"]
        if len(bodies) != 1:
            raise _unreadable_error()

        docs = [e for e in bodies[0] if tag(e) == "doc"]
        if len(docs) != 1:
            raise _unreadable_error()

        page_elements = list(docs[0])
        if any(tag(e) != "page" for e in page_elements):
            raise _unreadable_error()
    else:
        raise _unreadable_error()

    if len(page_elements) != expected_pages:
        raise _unreadable_error()

    pages = []
    total_words = 0

    for number, page in enumerate(page_elements, start=1):
        width = coordinate(page, "width")
        height = coordinate(page, "height")

        if width <= 0 or height <= 0:
            raise _unreadable_error()

        words = []

        for element in page:
            if tag(element) != "word" or len(element):
                raise _unreadable_error()

            x0 = coordinate(element, "xMin")
            y0 = coordinate(element, "yMin")
            x1 = coordinate(element, "xMax")
            y1 = coordinate(element, "yMax")

            if x1 < x0 or y1 < y0:
                raise _unreadable_error()

            word_text = clean_text(element.text or "")
            if not word_text:
                continue

            total_words += 1
            if total_words > limits.max_words:
                raise _error(
                    "pdf_troppo_complesso",
                    "Il documento contiene troppo testo per essere letto. "
                    "Prova a dividerlo in più file.",
                )

            words.append(Word(word_text, x0, y0, x1, y1))

        text_chars = sum(
            char.isalnum()
            for word in words
            for char in word.text
        )

        pages.append(
            PageContent(
                number=number,
                width=width,
                height=height,
                words=tuple(words),
                needs_ocr=text_chars < limits.min_page_text_chars,
            )
        )

    return pages


# Soglia prudenziale di superficie raster rispetto alla pagina.
RASTER_AREA_THRESHOLD = 0.15


def _detect_raster_pages(path, pages, limits):
    result = _run_tool(
        [_find_tool("pdfimages"), "-list", path],
        timeout=limits.tool_timeout_seconds,
        max_memory=limits.max_tool_memory_bytes, max_output=limits.max_tool_output_bytes,
    )

    if result.returncode != 0:
        raise _unreadable_error()

    lines = result.stdout.decode("utf-8", errors="strict").splitlines()

    if len(lines) < 2 or not lines[0].strip().startswith("page"):
        raise _unreadable_error()

    page_map = {page.number: page for page in pages}
    coverage = {}

    for line in lines[2:]:
        if not line.strip():
            continue

        fields = line.split()

        if len(fields) < 16:
            raise _unreadable_error()

        try:
            number = int(fields[0])
            width = int(fields[3])
            height = int(fields[4])
            x_ppi = float(fields[-4])
            y_ppi = float(fields[-3])
        except (ValueError, OverflowError) as exc:
            raise _unreadable_error() from exc

        if number not in page_map:
            raise _unreadable_error()

        # Le maschere non rappresentano immagini indipendenti.
        if fields[2] in {"mask", "smask", "stencil"}:
            continue

        if fields[2] != "image":
            raise _unreadable_error()

        if (
            width <= 0 or height <= 0
            or not math.isfinite(x_ppi)
            or not math.isfinite(y_ppi)
            or x_ppi <= 0 or y_ppi <= 0
        ):
            # In caso di dubbio richiediamo OCR.
            coverage[number] = 1.0
            continue

        page = page_map[number]
        image_area = (width * 72 / x_ppi) * (height * 72 / y_ppi)
        page_area = page.width * page.height

        coverage[number] = (
            coverage.get(number, 0.0)
            + image_area / page_area
        )

    return {
        number for number, ratio in coverage.items()
        if ratio >= RASTER_AREA_THRESHOLD
    }


def extract_pdf_pages(
    content: bytes,
    limits: StatementLimits | None = None,
    *,
    work_dir: str | None = None,
) -> PdfTextExtraction:
    """Legge un PDF nativo e restituisce le parole con coordinate, pagina per pagina.

    Le pagine senza testo sufficiente sono segnate con `needs_ocr=True`.
    `work_dir` indica dove creare la cartella temporanea (di default quella di sistema).
    """
    limits = limits or get_default_limits()
    validate_pdf_bytes(content, limits)

    temp_dir = tempfile.mkdtemp(prefix="bank-pdf-", dir=work_dir)
    try:
        path = os.path.join(temp_dir, "document.pdf")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)

        page_count, encrypted, copy_allowed = _read_pdf_info(path, limits)
        if not copy_allowed:
            raise _protected_error()
        if page_count > limits.max_pages:
            raise _error(
                "pdf_troppe_pagine",
                f"Il documento ha troppe pagine (massimo {numero_in_lettere(limits.max_pages)}). "
                "Dividilo in più file.",
            )

        result = _run_tool(
            [
                _find_tool("pdftotext"),
                "-bbox",
                "-enc",
                "UTF-8",
                "-f",
                "1",
                "-l",
                str(page_count),
                path,
                "-",
            ],
            timeout=limits.tool_timeout_seconds,
            max_memory=limits.max_tool_memory_bytes, max_output=limits.max_tool_output_bytes,
        )
        if result.returncode != 0:
            message = _stderr_text(result)
            if "incorrect password" in message or "not allowed" in message:
                raise _protected_error()
            logger.warning("Lettura PDF non riuscita (codice %s)", result.returncode)
            raise _unreadable_error()

        pages = _parse_bbox_output(
            result.stdout.decode("utf-8", errors="replace"), page_count, limits
        )
        raster_pages = _detect_raster_pages(path, pages, limits)

        pages = [
            replace(page, needs_ocr=True)
            if page.number in raster_pages else page
            for page in pages
        ]

        return PdfTextExtraction(
            page_count=page_count, pages=tuple(pages), encrypted=encrypted
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def render_pdf_page(
    content: bytes,
    page_number: int,
    *,
    dpi: int,
    limits: StatementLimits | None = None,
    work_dir: str | None = None,
) -> bytes:
    """Rende una singola pagina di un PDF come PNG, con gli stessi limiti di risorse della lettura testuale."""
    limits = limits or get_default_limits()
    validate_pdf_bytes(content, limits)

    temp_dir = tempfile.mkdtemp(prefix="bank-pdf-", dir=work_dir)
    try:
        path = os.path.join(temp_dir, "document.pdf")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)

        prefix = os.path.join(temp_dir, "page")
        result = _run_tool(
            [
                _find_tool("pdftoppm"),
                "-png",
                "-r",
                str(dpi),
                "-f",
                str(page_number),
                "-l",
                str(page_number),
                "-singlefile",
                path,
                prefix,
            ],
            timeout=limits.tool_timeout_seconds,
            max_memory=limits.max_tool_memory_bytes, max_output=limits.max_tool_output_bytes,
        )
        if result.returncode != 0:
            logger.warning("Rendering PDF non riuscito (codice %s)", result.returncode)
            raise _unreadable_error()

        image_path = prefix + ".png"
        if os.path.getsize(image_path) > limits.max_tool_output_bytes:
            raise _error(
                "output_troppo_grande",
                "La pagina è troppo grande da elaborare. Riduci la risoluzione della scansione.",
            )
        with open(image_path, "rb") as image:
            return image.read()
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
