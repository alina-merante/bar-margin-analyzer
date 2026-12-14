"""Test dell'estrazione di testo dai PDF nativi con Poppler reale (documenti sintetici)."""

import logging
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bank_pdf_documents import bank_pdfs  # noqa: E402,F401 - pytest fixture
from app.services import bank_pdf_text  # noqa: E402
from app.services.bank_pdf_text import BankPdfError, extract_pdf_pages  # noqa: E402
from app.services.bank_statement_common import StatementLimits  # noqa: E402

pytestmark = pytest.mark.skipif(
    shutil.which("pdftotext") is None or shutil.which("pdfinfo") is None,
    reason="Poppler (pdftotext, pdfinfo) non disponibile",
)


def test_poppler_tools_are_available():
    assert shutil.which("pdftotext")
    assert shutil.which("pdfinfo")


def test_native_multipage_pdf_returns_words_with_coordinates(bank_pdfs):
    extraction = extract_pdf_pages(bank_pdfs["a_dare_avere.pdf"])

    assert extraction.page_count == 2
    assert [page.number for page in extraction.pages] == [1, 2]
    assert extraction.ocr_pages == ()
    assert not extraction.requires_ocr
    assert not extraction.encrypted

    first = extraction.pages[0]
    assert (first.width, first.height) == (595.0, 842.0)
    words = {word.text: word for word in first.words}
    # Gli importi in dare sono allineati a destra a x=420.
    assert abs(words["1.234,56"].x1 - 420) < 1
    assert abs(words["Dare"].x1 - 420) < 1
    assert words["Dare"].y0 < words["1.234,56"].y0
    assert all(word.x0 < word.x1 and word.y0 < word.y1 for word in first.words)
    assert "Pagina" in {word.text for word in extraction.pages[1].words}


def test_scanned_pdf_requires_ocr_on_every_page(bank_pdfs):
    extraction = extract_pdf_pages(bank_pdfs["scansione.pdf"])

    assert extraction.page_count == 2
    assert extraction.ocr_pages == (1, 2)
    assert extraction.requires_ocr
    assert all(not page.words for page in extraction.pages)


def test_mixed_pdf_flags_only_pages_without_text(bank_pdfs):
    extraction = extract_pdf_pages(bank_pdfs["misto.pdf"])

    assert extraction.ocr_pages == (2,)
    assert extraction.pages[0].words and not extraction.pages[0].needs_ocr
    assert extraction.pages[1].needs_ocr


def test_page_with_a_few_characters_is_not_treated_as_readable(bank_pdfs):
    limits = StatementLimits(min_page_text_chars=100000)

    assert extract_pdf_pages(bank_pdfs["b_importo_iso.pdf"], limits).ocr_pages == (1,)


def test_encrypted_pdf_with_open_permissions_is_read(bank_pdfs):
    extraction = extract_pdf_pages(bank_pdfs["cifrato_apribile.pdf"])

    assert extraction.encrypted
    assert extraction.page_count == 1


@pytest.mark.parametrize("name", ["cifrato_con_password.pdf", "copia_vietata.pdf"])
def test_protected_pdf_is_rejected_with_italian_message(bank_pdfs, name):
    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(bank_pdfs[name])

    assert error.value.code == "pdf_protetto"
    assert "password" in str(error.value)


def test_corrupted_and_invalid_documents_are_rejected(bank_pdfs):
    valid = bank_pdfs["b_importo_iso.pdf"]
    cases = {
        b"": "pdf_vuoto",
        b"Questo non e' un PDF": "pdf_non_valido",
        b"\x89PNG\r\n\x1a\n" + b"0" * 200: "pdf_non_valido",
        b"%PDF-1.7\nsolo spazzatura senza struttura": "pdf_non_leggibile",
        valid[: len(valid) // 2]: "pdf_non_leggibile",
    }
    for content, code in cases.items():
        with pytest.raises(BankPdfError) as error:
            extract_pdf_pages(content)
        assert error.value.code == code, code
        assert error.value.status_code in {422}
        assert error.value.args[0]  # messaggio sempre presente


def test_header_may_follow_a_short_prefix():
    bank_pdf_text.validate_pdf_bytes(b"\xef\xbb\xbf" + b"%PDF-1.7\n" + b"0" * 10)


def test_size_limit_is_enforced_before_running_poppler(bank_pdfs, monkeypatch):
    monkeypatch.setattr(
        bank_pdf_text, "_run_tool", lambda *a, **k: pytest.fail("Poppler non deve partire")
    )

    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(bank_pdfs["b_importo_iso.pdf"], StatementLimits(max_pdf_bytes=100))

    assert error.value.code == "pdf_troppo_grande"
    assert error.value.status_code == 413
    assert "MB" in str(error.value)


def test_default_limits_are_the_agreed_ones():
    limits = StatementLimits()

    assert limits.max_pdf_bytes == 20 * 1024 * 1024
    assert limits.max_pages == 30
    assert limits.max_transactions == 5000


def test_page_limit_is_enforced(bank_pdfs):
    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(bank_pdfs["a_dare_avere.pdf"], StatementLimits(max_pages=1))

    assert error.value.code == "pdf_troppe_pagine"
    assert "massimo uno" in str(error.value)


def test_word_limit_is_enforced(bank_pdfs):
    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(bank_pdfs["a_dare_avere.pdf"], StatementLimits(max_words=10))

    assert error.value.code == "pdf_troppo_complesso"


def test_tool_output_is_capped(bank_pdfs):
    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(
            bank_pdfs["a_dare_avere.pdf"], StatementLimits(max_tool_output_bytes=100)
        )

    assert error.value.code == "output_troppo_grande"


def _fake_tool(tmp_path, body: str) -> str:
    script = tmp_path / "fake-tool.sh"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def _process_is_gone(pid: int) -> bool:
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_timeout_kills_the_process_and_cleans_temporary_files(bank_pdfs, tmp_path, monkeypatch):
    pid_file = tmp_path / "pid"
    script = _fake_tool(tmp_path, f'echo $$ > "{pid_file}"\nsleep 30\n')
    monkeypatch.setattr(bank_pdf_text, "_find_tool", lambda name: script)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    started = time.monotonic()
    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(
            bank_pdfs["b_importo_iso.pdf"],
            StatementLimits(tool_timeout_seconds=0.5),
            work_dir=str(work_dir),
        )

    assert time.monotonic() - started < 10
    assert error.value.code == "timeout"
    assert "troppo tempo" in str(error.value)
    assert _process_is_gone(int(pid_file.read_text()))
    assert os.listdir(work_dir) == []


def test_runaway_output_is_stopped(bank_pdfs, tmp_path, monkeypatch):
    script = _fake_tool(tmp_path, "head -c 50000000 /dev/zero\n")
    monkeypatch.setattr(bank_pdf_text, "_find_tool", lambda name: script)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(
            bank_pdfs["b_importo_iso.pdf"],
            StatementLimits(max_tool_output_bytes=100_000),
            work_dir=str(work_dir),
        )

    assert error.value.code == "output_troppo_grande"
    assert os.listdir(work_dir) == []


@pytest.mark.parametrize(
    "document",
    ["b_importo_iso.pdf", "scansione.pdf", "cifrato_con_password.pdf"],
)
def test_temporary_files_are_removed_on_success_and_on_failure(bank_pdfs, tmp_path, document):
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    try:
        extract_pdf_pages(bank_pdfs[document], work_dir=str(work_dir))
    except BankPdfError:
        pass

    assert os.listdir(work_dir) == []


def test_temporary_files_are_removed_when_validation_inside_fails(tmp_path, monkeypatch):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    monkeypatch.setattr(
        bank_pdf_text, "_read_pdf_info", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    with pytest.raises(RuntimeError):
        extract_pdf_pages(b"%PDF-1.7\n" + b"0" * 50, work_dir=str(work_dir))

    assert os.listdir(work_dir) == []


def test_processes_are_started_without_shell_and_with_separate_arguments(bank_pdfs, monkeypatch):
    calls = []
    original = subprocess.Popen

    def spy(args, **kwargs):
        calls.append((args, kwargs))
        return original(args, **kwargs)

    monkeypatch.setattr(bank_pdf_text.subprocess, "Popen", spy)
    extract_pdf_pages(bank_pdfs["b_importo_iso.pdf"])

    assert all(Path(args[0]).name == "prlimit" for args, _ in calls)
    assert all(args[1] == "--as=536870912:536870912" for args, _ in calls)
    assert all(args[2] == "--" for args, _ in calls)
    assert [Path(args[3]).name for args, _ in calls] == ["pdfinfo", "pdftotext", "pdfimages"]
    for args, kwargs in calls:
        assert isinstance(args, list)
        assert not kwargs.get("shell")
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert Path(args[-1]).name == "-" or Path(args[-1]).name == "document.pdf"


def test_missing_poppler_is_reported_in_plain_italian(bank_pdfs, monkeypatch):
    monkeypatch.setattr(bank_pdf_text.shutil, "which", lambda name: None)

    with pytest.raises(BankPdfError) as error:
        extract_pdf_pages(bank_pdfs["b_importo_iso.pdf"])

    assert error.value.code == "strumento_non_disponibile"
    assert error.value.status_code == 503


def test_document_text_is_never_logged(bank_pdfs, caplog):
    caplog.set_level(logging.DEBUG)

    extract_pdf_pages(bank_pdfs["a_dare_avere.pdf"])
    with pytest.raises(BankPdfError):
        extract_pdf_pages(bank_pdfs["a_dare_avere.pdf"][:300])

    for secret in ("Rossi", "Bianchi", "1.234,56", "2.434,94", "ESEMPIO"):
        assert secret not in caplog.text


def test_limits_can_be_configured_from_the_environment():
    limits = StatementLimits.from_env(
        {
            "BANK_STATEMENT_MAX_PAGES": "5",
            "BANK_STATEMENT_MAX_PDF_BYTES": "1048576",
            "BANK_STATEMENT_TOOL_TIMEOUT_SECONDS": "2.5",
            "UNRELATED": "x",
        }
    )

    assert (limits.max_pages, limits.max_pdf_bytes, limits.tool_timeout_seconds) == (5, 1048576, 2.5)
    assert limits.max_transactions == 5000
    for bad in ("0", "-3", "molte"):
        with pytest.raises(ValueError):
            StatementLimits.from_env({"BANK_STATEMENT_MAX_PAGES": bad})
