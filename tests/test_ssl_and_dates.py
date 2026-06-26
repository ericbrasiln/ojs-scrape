"""Testes de regressão para SSL bypass e normalização de datas OAI-PMH.

Cobre as melhorias do issue #9:
- ``verify_ssl=False`` no construtor de ``OAIPMHClient``
- Flag ``--no-verify-ssl`` na CLI
- Normalização de datas ``YYYY`` → ``YYYY-MM-DD`` em ``_record_params``
"""

from __future__ import annotations

import warnings

import pytest

from ojs_scrape.oaipmh import OAIPMHClient, _normalize_oai_date, _record_params

# ─── SSL bypass ───────────────────────────────────────────────────────


def test_client_defaults_to_verify_ssl_true() -> None:
    """Por padrão, verify_ssl=True (backward-compatible)."""
    client = OAIPMHClient("https://example.test/oai", delay=0)
    assert client.verify_ssl is True
    client.close()


def test_client_verify_ssl_false_emits_warning() -> None:
    """verify_ssl=False emite warning de segurança."""
    with pytest.warns(UserWarning, match="SSL certificate verification disabled"):
        client = OAIPMHClient("https://example.test/oai", delay=0, verify_ssl=False)
    assert client.verify_ssl is False
    client.close()


def test_client_verify_ssl_true_no_warning() -> None:
    """verify_ssl=True (default) não emite warning."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        client = OAIPMHClient("https://example.test/oai", delay=0)
    assert client.verify_ssl is True
    client.close()


# ─── Normalização de datas ────────────────────────────────────────────


def test_normalize_oai_date_from_yyyy() -> None:
    """YYYY sem mês vira YYYY-01-01 para from_date."""
    assert _normalize_oai_date("2000", is_until=False) == "2000-01-01"


def test_normalize_oai_date_until_yyyy() -> None:
    """YYYY sem mês vira YYYY-12-31 para until_date."""
    assert _normalize_oai_date("2026", is_until=True) == "2026-12-31"


def test_normalize_oai_date_full_date_unchanged() -> None:
    """YYYY-MM-DD passa direto, sem transformação."""
    assert _normalize_oai_date("2000-01-15") == "2000-01-15"
    assert _normalize_oai_date("2000-01-15", is_until=True) == "2000-01-15"


def test_normalize_oai_date_yyyy_mm_unchanged() -> None:
    """YYYY-MM passa inalterado (não é expandido pela função)."""
    assert _normalize_oai_date("2000-06") == "2000-06"


def test_record_params_normalizes_from_date() -> None:
    """_record_params normaliza YYYY para YYYY-MM-DD automaticamente."""
    params = _record_params("ListRecords", "oai_dc", "2000", None, None)
    assert params["from"] == "2000-01-01"


def test_record_params_normalizes_until_date() -> None:
    """_record_params normaliza YYYY para YYYY-12-31 no until."""
    params = _record_params("ListRecords", "oai_dc", None, "2026", None)
    assert params["until"] == "2026-12-31"


def test_record_params_passes_full_date_unchanged() -> None:
    """_record_params não altera datas já no formato YYYY-MM-DD."""
    params = _record_params("ListRecords", "oai_dc", "2000-01-01", "2026-12-31", None)
    assert params["from"] == "2000-01-01"
    assert params["until"] == "2026-12-31"


def test_record_params_omits_none_dates() -> None:
    """_record_params omite from/until quando None."""
    params = _record_params("ListRecords", "oai_dc", None, None, None)
    assert "from" not in params
    assert "until" not in params
