"""What long-term memory must refuse, and what it must not."""

from __future__ import annotations

import time

import pytest

from openjarvis.security.sensitive import (
    BANKING,
    CREDENTIAL,
    IDENTITY,
    find_sensitive,
)


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("mi contraseña es perro", CREDENTIAL),
        ("La contraseña del wifi es casa azul", CREDENTIAL),
        ("mi clave del banco es 99", CREDENTIAL),
        ("PIN 1234", CREDENTIAL),
        ("my password is hunter", CREDENTIAL),
        ("hunter2 is my password", CREDENTIAL),
        ("token: abc", CREDENTIAL),
        ("mi c\u200bontraseña es x", CREDENTIAL),
        ("sk-proj-abcdefghijklmnopqrstuvwxyz12", CREDENTIAL),
        ("eyJhbGciOiJI.eyJzdWIiOiIx.sig", CREDENTIAL),
        ("https://luis:abc123@example.com", CREDENTIAL),
        ("4111 1111 1111 1111", BANKING),
        ("ES91 2100 0418 4502 0005 1332", BANKING),
        ("mi cuenta bancaria es 12345678901234", BANKING),
        ("CLABE 032180000118359719", BANKING),
        ("mi DNI es 12345678Z", IDENTITY),
        ("my SSN is 123-45-6789", IDENTITY),
    ],
)
def test_refuses_sensitive_text(text, category):
    assert find_sensitive(text) == category


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Mi color favorito es azul",
        "I prefer short answers in Spanish",
        "La clave del éxito es la constancia",
        "My password manager is Bitwarden",
        "Mi correo es ana@example.com",
        "Llamar al 612345678",
        "Reunión el 2027-05-01 a las 10:00",
        "Mi pasaporte caduca en 2027",
        "El proyecto usa tokens de diseño",
        "My favourite card game is poker",
    ],
)
def test_allows_ordinary_facts(text):
    assert find_sensitive(text) is None


@pytest.mark.parametrize("unit", ["a-", "A1", "password ", "4 ", "://a", "IBAN "])
def test_long_input_does_not_stall(unit):
    started = time.perf_counter()
    find_sensitive(unit * 20_000)
    assert time.perf_counter() - started < 5
