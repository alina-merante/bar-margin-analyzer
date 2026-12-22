"""Tipi, limiti ed errori condivisi dai servizi di lettura degli estratti conto.

I limiti sono definiti in un solo punto (`StatementLimits`) e possono essere
cambiati con variabili d'ambiente o passando un'istanza diversa alle funzioni.
Il parser dei movimenti lavora su `PageContent`, quindi non dipende dalla
sorgente del testo (PDF nativo oggi, OCR in seguito).
"""

from __future__ import annotations

import math
import os
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Mapping

ENV_PREFIX = "BANK_STATEMENT_"

_ENV_FIELDS = {
    "MAX_PDF_BYTES": ("max_pdf_bytes", int),
    "MAX_PAGES": ("max_pages", int),
    "MAX_TRANSACTIONS": ("max_transactions", int),
    "MAX_WORDS": ("max_words", int),
    "MAX_TOOL_MEMORY_BYTES": ("max_tool_memory_bytes", int),
    "TOOL_TIMEOUT_SECONDS": ("tool_timeout_seconds", float),
    "MAX_TOOL_OUTPUT_BYTES": ("max_tool_output_bytes", int),
    "MIN_PAGE_TEXT_CHARS": ("min_page_text_chars", int),
}


@dataclass(frozen=True)
class StatementLimits:
    max_pdf_bytes: int = 20 * 1024 * 1024
    max_pages: int = 30
    max_transactions: int = 5000
    max_words: int = 300_000
    max_tool_memory_bytes: int = 512 * 1024 * 1024
    tool_timeout_seconds: float = 30.0
    max_tool_output_bytes: int = 32 * 1024 * 1024
    # Sotto questa soglia di caratteri alfanumerici una pagina è considerata
    # priva di testo leggibile e quindi da sottoporre a OCR.
    min_page_text_chars: int = 20

    def __post_init__(self) -> None:
        for name in (
            "max_pdf_bytes",
            "max_pages",
            "max_transactions",
            "max_words",
            "max_tool_memory_bytes",
            "tool_timeout_seconds",
            "max_tool_output_bytes",
            "min_page_text_chars",
        ):
            value = getattr(self, name)
            if value <= 0 or (
                isinstance(value, float) and not math.isfinite(value)
            ):
                raise ValueError(f"{name} deve essere positivo e finito")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "StatementLimits":
        environ = os.environ if environ is None else environ
        overrides = {}
        for suffix, (field_name, cast) in _ENV_FIELDS.items():
            raw = environ.get(f"{ENV_PREFIX}{suffix}")
            if raw is None or not raw.strip():
                continue
            try:
                overrides[field_name] = cast(raw.strip())
            except ValueError as exc:
                raise ValueError(
                    f"Valore non valido per {ENV_PREFIX}{suffix}"
                ) from exc
        return replace(cls(), **overrides)


def get_default_limits() -> StatementLimits:
    return StatementLimits.from_env()


class BankStatementError(ValueError):
    """Errore gestibile con un messaggio semplice, in italiano, per l'utente."""

    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class Word:
    """Parola con riquadro in punti PDF (origine in alto a sinistra)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def x_center(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def y_center(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(frozen=True)
class PageContent:
    """Contenuto testuale di una pagina, indipendente da PDF o OCR."""

    number: int
    width: float
    height: float
    words: tuple[Word, ...] = field(default_factory=tuple)
    needs_ocr: bool = False
    source: str = "pdf_text"



_UNITS = (
    "zero", "uno", "due", "tre", "quattro", "cinque",
    "sei", "sette", "otto", "nove", "dieci", "undici",
    "dodici", "tredici", "quattordici", "quindici",
    "sedici", "diciassette", "diciotto", "diciannove",
)
_TENS = (
    "", "", "venti", "trenta", "quaranta", "cinquanta",
    "sessanta", "settanta", "ottanta", "novanta",
)


def numero_in_lettere(numero: int) -> str:
    """Converte un intero non negativo in parole italiane."""
    if isinstance(numero, bool) or not isinstance(numero, int):
        raise ValueError("È richiesto un numero intero")
    if numero < 0 or numero > 999999:
        raise ValueError("Numero fuori dall'intervallo supportato")

    def convert_small(n: int) -> str:
        if n < 20:
            return _UNITS[n]

        if n < 100:
            tens, unit = divmod(n, 10)
            word = _TENS[tens]
            if unit in (1, 8):
                word = word[:-1]
            return word + (_UNITS[unit] if unit else "")

        hundreds, remainder = divmod(n, 100)
        elide = remainder == 8 or 80 <= remainder < 90
        prefix = (
            ("cent" if elide else "cento")
            if hundreds == 1
            else _UNITS[hundreds] + ("cent" if elide else "cento")
        )
        return prefix + (convert_small(remainder) if remainder else "")

    if numero < 1000:
        result = convert_small(numero)
    else:
        thousands, remainder = divmod(numero, 1000)

        if thousands == 1:
            prefix = "mille"
        else:
            multiplier = convert_small(thousands)
            if multiplier.endswith("uno"):
                multiplier = multiplier[:-3] + "un"
            prefix = multiplier + "mila"

        result = prefix + (convert_small(remainder) if remainder else "")

    if numero > 3 and result.endswith("tre"):
        result = result[:-3] + "tré"

    return result


def clean_text(value: str) -> str:
    """Toglie caratteri di controllo e normalizza gli spazi."""
    kept = (
        " " if unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} else char
        for char in value
    )
    return " ".join("".join(kept).split())
