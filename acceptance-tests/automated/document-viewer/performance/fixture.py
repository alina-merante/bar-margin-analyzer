import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]

sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend/tests"))
sys.path.insert(0, str(ROOT / "acceptance-tests/fixtures"))

from bank_test_database import get_bank_test_engine
from bank_pdf_support import (
    Col,
    build_page,
    generate_pdfs,
    node_available,
)


def generate(directory, token):
    assert re.fullmatch(r"[a-f0-9]{12}", token)
    assert node_available()

    today = date.today()
    filename = f"AT-PDF-PERF-{token}.pdf"

    cols = {
        "date": Col(40),
        "desc": Col(130),
        "debit": Col(420, "right"),
        "credit": Col(520, "right"),
    }

    headers = [{
        "date": "Data contabile",
        "desc": "Descrizione",
        "debit": "Dare",
        "credit": "Avere",
    }]

    pages = []

    for number in range(1, 4):
        rows = [
            {
                "date": today.replace(day=1).strftime("%d/%m/%Y"),
                "desc": f"Bonifico AT {token} P{number}",
                "debit": f"{100 * number},00",
            },
            {
                "date": today.replace(day=1).strftime("%d/%m/%Y"),
                "desc": f"Incasso AT {token} P{number}",
                "credit": f"{250 * number},00",
            },
        ]

        pages.append(build_page(cols, headers, rows))

    directory = Path(directory).resolve()

    generate_pdfs({filename: pages}, directory)

    return {
        "filename": filename,
        "path": str(directory / filename),
        "pages": len(pages),
        "month": today.month,
        "year": today.year,
    }


if __name__ == "__main__":
    engine = get_bank_test_engine()

    try:
        result = generate(sys.argv[1], sys.argv[2])
        print(json.dumps(result))
    finally:
        engine.dispose()
