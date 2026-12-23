import io
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bank_pdf_support import generate_pdfs, image_page, text  # noqa: E402
from app.services import sales_pdf_import  # noqa: E402
from app.services.document_ocr import OcrPageRead, OcrWord  # noqa: E402
from app.services.sales_import import SalesImportError  # noqa: E402

PAGE_WIDTH, PAGE_HEIGHT = 595, 842
FONT_PATH = Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
HEADER = (150, [(40, "Codice PLU"), (110, "Prodotto"), (300, "Quantità"), (370, "Prezzo"), (460, "Totale")])


def _has_real_ocr():
    return shutil.which("tesseract") is not None and FONT_PATH.exists() and _has_ita()


def _has_ita():
    try:
        import pytesseract

        return "ita" in pytesseract.get_languages(config="")
    except Exception:
        return False


def _png(width=PAGE_WIDTH, height=PAGE_HEIGHT):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, "PNG")
    return buffer.getvalue()


def _ocr_row(y, product, quantity, total, confidence=95.0):
    """Parole OCR di una riga dati, allineate alle colonne dell'intestazione."""
    return [
        OcrWord(product, 110, y, 170, y + 9, confidence),
        OcrWord(quantity, 300, y, 320, y + 9, confidence),
        OcrWord(total, 460, y, 500, y + 9, confidence),
    ]


def _fake_read(words_by_call):
    """Sostituisce read_page_words: restituisce le parole previste, una lista per chiamata."""
    calls = iter(words_by_call)

    def fake(image, attempts=None):
        return OcrPageRead(
            attempt="fake",
            width=float(image.width),
            height=float(image.height),
            words=tuple(next(calls)),
        )

    return fake


@pytest.fixture
def mixed_pdf(tmp_path):
    """Pagina 1 con testo e intestazione, pagine 2 e 3 solo immagine."""
    first = {
        "width": PAGE_WIDTH,
        "height": PAGE_HEIGHT,
        "items": [
            text(50, 50, "Vendite per prodotto"),
            *(text(x, HEADER[0], value) for x, value in HEADER[1]),
            text(40, 170, "101"), text(110, 170, "Margherita"), text(300, 170, "2,5"),
            text(370, 170, "10,00"), text(460, 170, "25,00"),
        ],
    }
    return generate_pdfs({"mixed.pdf": [first, image_page(), image_page()]}, tmp_path)["mixed.pdf"]


def test_mixed_pdf_ocrs_only_pages_without_text_and_keeps_text_rows(monkeypatch, mixed_pdf):
    rendered = []
    reads = [
        _ocr_row(170, "Tonno", "3", "30,00") + _ocr_row(186, "Tonno", "3", "30,00"),
        _ocr_row(170, "Acqua", "1", "1,50"),
    ]

    def fake_render(content, page_number, **kwargs):
        rendered.append(page_number)
        return _png()

    monkeypatch.setattr(sales_pdf_import.bank_pdf_text, "render_pdf_page", fake_render)
    monkeypatch.setattr(sales_pdf_import, "read_page_words", _fake_read([reads[0], reads[1]]))

    result = sales_pdf_import.parse_sales_document(mixed_pdf, "pdf", date_order="dmy")

    assert rendered == [2, 3]
    assert [row.product for row in result.rows] == ["Margherita", "Tonno", "Tonno", "Acqua"]
    assert [row.source_page for row in result.rows] == [1, 2, 2, 3]
    assert result.rows[1].quantity == Decimal("3")
    assert result.rows[1].total == Decimal("30.00")
    assert result.status == sales_pdf_import.STATUS_REVIEW_REQUIRED
    assert result.ocr_used is True
    assert sales_pdf_import.OCR_REVIEW_NOTE in result.notes


def test_mixed_pdf_with_unreadable_ocr_page_is_partial(monkeypatch, mixed_pdf):
    monkeypatch.setattr(sales_pdf_import.bank_pdf_text, "render_pdf_page", lambda *a, **k: _png())
    monkeypatch.setattr(sales_pdf_import, "read_page_words", _fake_read([_ocr_row(170, "Tonno", "3", "30,00"), []]))

    result = sales_pdf_import.parse_sales_document(mixed_pdf, "pdf", date_order="dmy")

    assert result.status == sales_pdf_import.STATUS_PARTIAL
    assert result.ocr_pages == (3,)
    assert sales_pdf_import.INCOMPLETE_NOTE in result.notes
    assert [row.product for row in result.rows] == ["Margherita", "Tonno"]


def test_low_confidence_numeric_word_is_flagged_not_corrected(monkeypatch):
    image = _png()
    words = _ocr_row(150 + 20, "Tonno", "3", "30,00", confidence=95.0)
    words = [
        OcrWord(word.text, word.x0, word.y0, word.x1, word.y1, 35.0) if word.text == "3" else word
        for word in words
    ]
    header = [
        OcrWord("Prodotto", 110, 150, 170, 159, 95.0),
        OcrWord("Quantità", 300, 150, 360, 159, 95.0),
        OcrWord("Totale", 460, 150, 500, 159, 95.0),
    ]
    monkeypatch.setattr(sales_pdf_import, "read_page_words", _fake_read([header + words]))

    result = sales_pdf_import.parse_sales_document(image, "png", date_order="dmy")

    row = result.rows[0]
    assert row.quantity == Decimal("3")
    assert sales_pdf_import.OCR_UNCERTAIN_ISSUE in row.issues
    assert row.needs_review


def test_identical_ocr_rows_are_kept(monkeypatch):
    header = [
        OcrWord("Prodotto", 110, 150, 170, 159, 95.0),
        OcrWord("Quantità", 300, 150, 360, 159, 95.0),
        OcrWord("Totale", 460, 150, 500, 159, 95.0),
    ]
    rows = _ocr_row(170, "Tonno", "3", "30,00") + _ocr_row(186, "Tonno", "3", "30,00")
    monkeypatch.setattr(sales_pdf_import, "read_page_words", _fake_read([header + rows]))

    result = sales_pdf_import.parse_sales_document(_png(), "jpg", date_order="dmy")

    assert [row.product for row in result.rows] == ["Tonno", "Tonno"]
    assert result.status == sales_pdf_import.STATUS_REVIEW_REQUIRED


def test_image_without_table_requires_retake(monkeypatch):
    monkeypatch.setattr(
        sales_pdf_import,
        "read_page_words",
        _fake_read([[OcrWord("Grazie", 40, 40, 90, 50, 90.0)]]),
    )

    with pytest.raises(SalesImportError) as error:
        sales_pdf_import.parse_sales_document(_png(), "png")

    assert error.value.status_code == 422
    assert error.value.args[0] == sales_pdf_import.OCR_NO_TABLE_MESSAGE


def test_oversized_image_is_rejected_before_ocr(monkeypatch):
    called = []
    monkeypatch.setattr(sales_pdf_import, "read_page_words", lambda *a, **k: called.append(True))
    monkeypatch.setattr(sales_pdf_import, "MAX_OCR_PIXELS", 100)

    with pytest.raises(SalesImportError) as error:
        sales_pdf_import.parse_sales_document(_png(), "png")

    assert error.value.status_code == 413
    assert called == []


def test_unsupported_extension_is_rejected():
    with pytest.raises(SalesImportError) as error:
        sales_pdf_import.parse_sales_document(b"data", "docx")

    assert error.value.status_code == 415


def _render_table(table_rows):
    image = Image.new("RGB", (1000, 500), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(FONT_PATH), 26)
    for y, cells in table_rows:
        for x, value in cells:
            draw.text((x, y), value, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


REAL_ROWS = [
    (40, [(40, "Prodotto"), (500, "Quantita"), (760, "Totale")]),
    (110, [(40, "Margherita"), (500, "2"), (760, "20,00")]),
    (180, [(40, "Acqua"), (500, "3"), (760, "4,50")]),
]


@pytest.mark.skipif(not _has_real_ocr(), reason="Tesseract con lingua ita, font DejaVu o pytesseract non disponibili")
def test_real_ocr_reads_photographed_table():
    result = sales_pdf_import.parse_sales_document(_render_table(REAL_ROWS), "png", date_order="dmy")

    assert result.status == sales_pdf_import.STATUS_REVIEW_REQUIRED
    assert result.ocr_used is True
    assert any("Margherita" in (row.product or "") for row in result.rows)
    assert all(row.source_page == 1 for row in result.rows)


@pytest.mark.skipif(not _has_real_ocr(), reason="Tesseract con lingua ita, font DejaVu o pytesseract non disponibili")
def test_real_ocr_reads_scanned_pdf(tmp_path):
    image = Image.open(io.BytesIO(_render_table(REAL_ROWS))).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, "PDF")

    result = sales_pdf_import.parse_sales_document(buffer.getvalue(), "pdf", date_order="dmy")

    assert result.status == sales_pdf_import.STATUS_REVIEW_REQUIRED
    assert result.ocr_used is True
    assert result.page_count == 1


@pytest.mark.parametrize("quantity, valid", [
    ("1,2345", True),
    ("1,23456", False),
])
def test_ocr_quantity_four_decimal_boundary(monkeypatch, quantity, valid):
    header = [
        OcrWord("Prodotto", 110, 150, 170, 159, 95.0),
        OcrWord("Quantità", 300, 150, 360, 159, 95.0),
        OcrWord("Totale", 460, 150, 500, 159, 95.0),
    ]

    words = header + _ocr_row(170, "Tonno", quantity, "30,00")

    monkeypatch.setattr(
        sales_pdf_import, "read_page_words", _fake_read([words])
    )

    result = sales_pdf_import.parse_sales_document(
        _png(), "png", date_order="dmy"
    )
    row = result.rows[0]

    if valid:
        assert row.quantity == Decimal("1.2345")
        assert not any("quantità:" in issue for issue in row.issues)
    else:
        assert row.quantity is None
        assert "quantità: più di 4 decimali" in row.issues
