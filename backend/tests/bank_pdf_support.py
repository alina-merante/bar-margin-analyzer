"""Supporto ai test sugli estratti conto PDF: documenti sintetici, mai reali.

I PDF con testo nativo sono generati con pdf-lib (già dipendenza del frontend)
tramite `fixtures/bank_pdf/generate_pdfs.mjs`. Lo stesso layout descritto in
Python è anche convertito in parole con coordinate approssimate, per provare il
parser senza passare da Poppler.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.services.bank_statement_common import PageContent, Word

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "bank_pdf"
GENERATOR = FIXTURE_DIR / "generate_pdfs.mjs"
PDF_LIB = Path(__file__).resolve().parents[2] / "frontend" / "node_modules" / "pdf-lib"

PAGE_WIDTH = 595
PAGE_HEIGHT = 842


@dataclass(frozen=True)
class Col:
    x: float
    align: str = "left"


def text(x, y, value, *, align="left", bold=False, size=9) -> dict:
    return {"x": x, "y": y, "text": value, "align": align, "bold": bold, "size": size}


def build_page(
    cols: dict[str, Col],
    header_lines: list[dict[str, str]],
    rows: list[dict[str, str]],
    *,
    top_lines: tuple[str, ...] = (),
    footer_lines: tuple[str, ...] = (),
    header_y: float = 150,
    pitch: float = 16,
    line_pitch: float = 10,
) -> dict:
    """Descrive una pagina: righe iniziali, intestazione (anche su più righe), righe e piè di pagina.

    In `rows`, la descrizione può contenere "|" per andare a capo nella stessa riga.
    """
    items = []
    y = 50.0
    for line in top_lines:
        items.append(text(40, y, line, bold=True))
        y += 14

    if header_lines:
        y = header_y
        for line in header_lines:
            for key, label in line.items():
                col = cols[key]
                items.append(text(col.x, y, label, align=col.align, bold=True))
            y += 11
        y += 6
    else:
        y = header_y

    for row in rows:
        lines = row.get("desc", "").split("|") if "desc" in row else [""]
        for key, value in row.items():
            if key == "desc":
                continue
            col = cols[key]
            items.append(text(col.x, y, value, align=col.align))
        for offset, line in enumerate(lines):
            if line:
                items.append(text(cols["desc"].x, y + offset * line_pitch, line))
        y += pitch + (len(lines) - 1) * line_pitch

    for index, line in enumerate(footer_lines):
        items.append(text(40, 800 + index * 12, line, size=8))

    return {"width": PAGE_WIDTH, "height": PAGE_HEIGHT, "items": items}


def image_page(*, with_text: tuple[str, ...] = ()) -> dict:
    """Pagina di una scansione: solo immagine raster, nessun testo."""
    items = [text(40, 50 + 14 * index, line) for index, line in enumerate(with_text)]
    return {
        "width": PAGE_WIDTH,
        "height": PAGE_HEIGHT,
        "items": items,
        "images": [{"x": 30, "y": 30, "w": 535, "h": 780}],
    }


def page_to_content(page: dict, number: int, *, needs_ocr: bool = False) -> PageContent:
    """Converte una pagina descritta in Python in parole con coordinate approssimate."""
    words: list[Word] = []
    for item in page["items"]:
        size = item.get("size", 9)
        char_width = size * 0.5
        value = item["text"]
        total = char_width * len(value)
        start = item["x"] - total if item.get("align") == "right" else item["x"]
        cursor = start
        for token in value.split(" "):
            width = char_width * len(token)
            if token:
                words.append(
                    Word(token, cursor, item["y"], cursor + width, item["y"] + size * 0.93)
                )
            cursor += width + char_width
    return PageContent(
        number=number,
        width=page["width"],
        height=page["height"],
        words=tuple(words),
        needs_ocr=needs_ocr,
    )


def pages_to_content(pages: list[dict]) -> list[PageContent]:
    return [page_to_content(page, index + 1) for index, page in enumerate(pages)]


def node_available() -> bool:
    return shutil.which("node") is not None and PDF_LIB.exists()


def generate_pdfs(specification: dict[str, list[dict]], directory: Path) -> dict[str, bytes]:
    """Crea i PDF nativi con pdf-lib. `specification` mappa nome file → pagine."""
    if not node_available():
        pytest.skip("Node.js o pdf-lib non disponibili: impossibile generare PDF nativi")
    directory.mkdir(parents=True, exist_ok=True)
    spec_path = directory / "specification.json"
    spec_path.write_text(
        json.dumps({name: {"pages": pages} for name, pages in specification.items()}),
        encoding="utf-8",
    )
    subprocess.run(
        ["node", str(GENERATOR), str(spec_path), str(directory)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return {name: (directory / name).read_bytes() for name in specification}


# --------------------------------------------------------------------------- #
# PDF cifrato (RC4 40 bit, handler standard R2), costruito a mano.
# --------------------------------------------------------------------------- #

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def _rc4(key: bytes, data: bytes) -> bytes:
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


def build_encrypted_pdf(*, user_password: bytes = b"", allow_copy: bool = True) -> bytes:
    """PDF cifrato: con `user_password` non vuota serve la password per aprirlo."""
    permissions = 0xFFFFF0C0 | 4 | (16 if allow_copy else 0)
    permissions_signed = permissions - (1 << 32)
    permissions_bytes = permissions.to_bytes(4, "little")
    file_id = hashlib.md5(b"documento-sintetico").digest()

    padded_user = (user_password + _PAD)[:32]
    owner_key = hashlib.md5((b"proprietario" + _PAD)[:32]).digest()[:5]
    owner_entry = _rc4(owner_key, padded_user)
    key = hashlib.md5(padded_user + owner_entry + permissions_bytes + file_id).digest()[:5]
    user_entry = _rc4(key, _PAD)

    content = b"BT /F1 12 Tf 50 700 Td (Documento sintetico) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Filter /Standard /V 1 /R 2 /O <%s> /U <%s> /P %d >>"
        % (owner_entry.hex().encode(), user_entry.hex().encode(), permissions_signed),
    ]
    body = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref_at = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        body += b"%010d 00000 n \n" % offset
    body += (
        b"trailer\n<< /Size %d /Root 1 0 R /Encrypt 6 0 R /ID [<%s> <%s>] >>\n"
        % (len(objects) + 1, file_id.hex().encode(), file_id.hex().encode())
    )
    body += b"startxref\n%d\n%%%%EOF\n" % xref_at
    return bytes(body)
