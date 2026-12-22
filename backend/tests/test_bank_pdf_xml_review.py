import pytest

from app.services.bank_statement_common import StatementLimits
from app.services.bank_pdf_text import (
    BankPdfError,
    _parse_bbox_output,
)


def parse(xml):
    return _parse_bbox_output(xml, 1, StatementLimits())


WORD = (
    '<word xMin="10" yMin="20" '
    'xMax="100" yMax="30">Movimento</word>'
)


def page(content=WORD, width="595", height="842"):
    return (
        f'<page width="{width}" height="{height}">'
        f'{content}</page>'
    )


def test_reordered_attributes():
    xml = page(
        '<word yMin="20" xMax="100" '
        'xMin="10" yMax="30">Movimento</word>'
    )
    assert parse(xml)[0].words[0].text == "Movimento"


def test_poppler_namespace_and_doctype():
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE html PUBLIC '
        '"-//W3C//DTD XHTML 1.0 Transitional//EN" '
        '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        '<body><doc>' + page() + '</doc></body></html>'
    )
    assert len(parse(xml)[0].words) == 1


@pytest.mark.parametrize("xml", [
    page()[:-7],
    page(width="nan"),
    page(width="inf"),
    page(width="0"),
    page(height="-1"),
    page(WORD.replace('xMin="10"', 'xMin="200"')),
    page(WORD.replace('yMin="20"', 'yMin="nan"')),
    page(WORD.replace('xMin="10"', '')),
    page("<unknown/>"),
    "<invalid/>",
    page("<page/>"),
])
def test_invalid_xml_is_rejected(xml):
    with pytest.raises(BankPdfError):
        parse(xml)


def test_xml_entities_are_forbidden():
    xml = (
        '<!DOCTYPE page [<!ENTITY test "contenuto">]>'
        + page(WORD.replace("Movimento", "&test;"))
    )
    with pytest.raises(BankPdfError):
        parse(xml)


def test_xml_entities_standard_are_decoded():
    xml = page(WORD.replace("Movimento", "Rossi &amp; Bianchi"))
    assert parse(xml)[0].words[0].text == "Rossi & Bianchi"


def test_wrong_page_count_is_rejected():
    with pytest.raises(BankPdfError):
        _parse_bbox_output(page(), 2, StatementLimits())
