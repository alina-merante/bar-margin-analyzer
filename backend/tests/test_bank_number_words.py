import pytest

from app.services.bank_statement_common import numero_in_lettere


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (0, "zero"),
        (3, "tre"),
        (13, "tredici"),
        (113, "centotredici"),
        (213, "duecentotredici"),
        (1013, "milletredici"),
        (21113, "ventunmilacentotredici"),
        (999999, "novecentonovantanovemilanovecentonovantanove"),
        (1, "uno"),
        (21, "ventuno"),
        (23, "ventitré"),
        (33, "trentatré"),
        (103, "centotré"),
        (123, "centoventitré"),
        (203, "duecentotré"),
        (223, "duecentoventitré"),
        (1003, "milletré"),
        (1023, "milleventitré"),
        (21000, "ventunmila"),
        (23000, "ventitremila"),
        (28, "ventotto"),
        (101, "centouno"),
        (108, "centotto"),
        (180, "centottanta"),
        (1000, "mille"),
        (2000, "duemila"),
        (5000, "cinquemila"),
    ],
)
def test_numero_in_lettere(number, expected):
    assert numero_in_lettere(number) == expected


@pytest.mark.parametrize("number", [-1, 1000000, 1.5, True])
def test_numero_in_lettere_rejects_invalid_values(number):
    with pytest.raises(ValueError):
        numero_in_lettere(number)
