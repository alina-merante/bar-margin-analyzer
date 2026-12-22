import pytest

from bank_pdf_support import generate_pdfs, image_page
from bank_pdf_documents import statement_a_pages
from app.services.bank_pdf_text import extract_pdf_pages


@pytest.fixture(scope="module")
def raster_documents(tmp_path_factory):
    logo_page = statement_a_pages()[0]
    logo_page["images"] = [
        {"x": 450, "y": 30, "w": 80, "h": 40}
    ]

    return generate_pdfs(
        {
            "native.pdf": statement_a_pages(),
            "scan.pdf": [image_page()],
            "mixed.pdf": [
                image_page(with_text=(
                    "BANCA ESEMPIO - ESTRATTO CONTO CORRENTE",
                ))
            ],
            "logo.pdf": [logo_page],
        },
        tmp_path_factory.mktemp("bank_raster_review"),
    )


@pytest.mark.parametrize(
    "name, expected",
    [
        ("native.pdf", ()),
        ("scan.pdf", (1,)),
        ("mixed.pdf", (1,)),
        ("logo.pdf", ()),
    ],
)
def test_raster_detection(raster_documents, name, expected):
    result = extract_pdf_pages(raster_documents[name])
    assert result.ocr_pages == expected

    if name == "mixed.pdf":
        assert result.pages[0].words
