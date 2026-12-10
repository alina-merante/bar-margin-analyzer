"""Estratti conto SINTETICI con layout diversi. Nessun dato reale.

Ogni documento è descritto una sola volta (pagine in Python) e usato sia per
generare il PDF nativo con pdf-lib sia, nei test del parser, come parole.
"""

from __future__ import annotations

import pytest
from bank_pdf_support import (
    Col,
    build_encrypted_pdf,
    build_page,
    generate_pdfs,
    image_page,
    text,
)

# Layout A: Dare/Avere, data contabile e valuta, saldo progressivo.
COLS_A = {
    "date": Col(40),
    "value": Col(112),
    "desc": Col(184),
    "debit": Col(420, "right"),
    "credit": Col(485, "right"),
    "balance": Col(555, "right"),
}
HEADER_A = [
    {
        "date": "Data contabile",
        "value": "Data valuta",
        "desc": "Descrizione operazione",
        "debit": "Dare",
        "credit": "Avere",
        "balance": "Saldo",
    }
]

# Layout B: colonna Importo con segno, date ISO, formato numerico internazionale.
COLS_B = {
    "date": Col(40),
    "desc": Col(130),
    "amount": Col(440, "right"),
    "balance": Col(540, "right"),
}
HEADER_B = [{"date": "Date", "desc": "Description", "amount": "Amount", "balance": "Balance"}]

# Layout C: Uscite/Entrate, date con anno a due cifre, nessun saldo.
COLS_C = {
    "date": Col(40),
    "desc": Col(110),
    "debit": Col(450, "right"),
    "credit": Col(530, "right"),
}
HEADER_C = [{"date": "Data", "desc": "Causale", "debit": "Uscite", "credit": "Entrate"}]

# Layout D: intestazione su due righe, date senza anno, periodo nel testo.
COLS_D = {
    "date": Col(40),
    "value": Col(100),
    "desc": Col(165),
    "debit": Col(440, "right"),
    "credit": Col(520, "right"),
}
HEADER_D = [
    {"date": "Data", "value": "Data", "desc": "Descrizione", "debit": "Dare", "credit": "Avere"},
    {"date": "contabile", "value": "valuta"},
]


def statement_a_pages() -> list[dict]:
    first = build_page(
        COLS_A,
        HEADER_A,
        [
            {"desc": "Saldo iniziale al 01/01/2026", "balance": "1.000,00"},
            {
                "date": "02/01/2026", "value": "02/01/2026",
                "desc": "Pagamento POS Fornitore Rossi|Rif. operazione 12345",
                "debit": "120,50", "balance": "879,50",
            },
            {
                "date": "05/01/2026", "value": "07/01/2026",
                "desc": "Bonifico da Cliente Bianchi",
                "credit": "2.500,00", "balance": "3.379,50",
            },
            {
                "date": "10/01/2026", "value": "10/01/2026",
                "desc": "Addebito utenza luce",
                "debit": "1.234,56", "balance": "2.144,94",
            },
        ],
        top_lines=("BANCA ESEMPIO S.P.A.", "ESTRATTO CONTO - Periodo dal 01/01/2026 al 31/01/2026"),
        footer_lines=("Banca Esempio - documento di prova - Pagina 1 di 2",),
    )
    second = build_page(
        COLS_A,
        HEADER_A,
        [
            {
                "date": "15/01/2026", "value": "15/01/2026",
                "desc": "Incasso POS", "credit": "300,00", "balance": "2.444,94",
            },
            {
                "date": "20/01/2026", "value": "20/01/2026",
                "desc": "Commissioni bancarie", "debit": "10,00", "balance": "2.434,94",
            },
            {"desc": "Totale dare", "debit": "1.365,06"},
            {"desc": "Totale avere", "credit": "2.800,00"},
            {"desc": "Saldo finale al 31/01/2026", "balance": "2.434,94"},
        ],
        top_lines=("BANCA ESEMPIO S.P.A.",),
        footer_lines=("Banca Esempio - documento di prova - Pagina 2 di 2",),
    )
    return [first, second]


def statement_b_pages() -> list[dict]:
    return [
        build_page(
            COLS_B,
            HEADER_B,
            [
                {"desc": "Opening balance", "balance": "500.00"},
                {"date": "2026-02-01", "desc": "Card payment Supplier Ltd", "amount": "-45.30", "balance": "454.70"},
                {"date": "2026-02-02", "desc": "Salary deposit", "amount": "1,500.00", "balance": "1,954.70"},
                {"date": "2026-02-03", "desc": "Rent February", "amount": "-1,200.00", "balance": "754.70"},
                {"desc": "Closing balance", "balance": "754.70"},
            ],
            top_lines=("SAMPLE BANK PLC", "Account statement"),
        )
    ]


def statement_c_pages() -> list[dict]:
    return [
        build_page(
            COLS_C,
            HEADER_C,
            [
                {"date": "03/03/26", "desc": "Acquisto caffe in cialde", "debit": "89,90"},
                {"date": "03/03/26", "desc": "Acquisto caffe in cialde", "debit": "89,90"},
                {"date": "04/03/26", "desc": "Incasso pos giornaliero", "credit": "412,00"},
                {"date": "09/03/26", "desc": "Affitto locale", "debit": "1.100,00"},
            ],
            top_lines=("BANCA DEMO", "Movimenti del conto"),
        )
    ]


def statement_d_pages() -> list[dict]:
    return [
        build_page(
            COLS_D,
            HEADER_D,
            [
                {"date": "03/03", "value": "03/03", "desc": "Pagamento carta Fornitore Verdi", "debit": "76,40"},
                {"date": "30/03", "value": "31/03", "desc": "Accredito stipendi POS", "credit": "980,00"},
            ],
            top_lines=("BANCA CAMPIONE", "Estratto conto dal 01/03/2026 al 31/03/2026"),
        )
    ]


def free_text_pages() -> list[dict]:
    return [
        {
            "width": 595,
            "height": 842,
            "items": [
                text(40, 80 + 14 * index, line)
                for index, line in enumerate(
                    [
                        "Gentile cliente, la informiamo che le condizioni del conto",
                        "sono variate secondo quanto previsto dal contratto.",
                        "Per informazioni contatti la filiale di riferimento.",
                    ]
                )
            ],
        }
    ]


def mixed_pages() -> list[dict]:
    return [statement_a_pages()[0], image_page()]


@pytest.fixture(scope="session")
def bank_pdfs(tmp_path_factory) -> dict[str, bytes]:
    documents = generate_pdfs(
        {
            "a_dare_avere.pdf": statement_a_pages(),
            "b_importo_iso.pdf": statement_b_pages(),
            "c_uscite_entrate.pdf": statement_c_pages(),
            "d_intestazione_doppia.pdf": statement_d_pages(),
            "testo_libero.pdf": free_text_pages(),
            "scansione.pdf": [image_page(), image_page()],
            "misto.pdf": mixed_pages(),
        },
        tmp_path_factory.mktemp("bank_pdfs"),
    )
    documents["cifrato_con_password.pdf"] = build_encrypted_pdf(user_password=b"segreta")
    documents["copia_vietata.pdf"] = build_encrypted_pdf(allow_copy=False)
    documents["cifrato_apribile.pdf"] = build_encrypted_pdf(allow_copy=True)
    return documents
