"""The frozen engine's entry point (packaging/engine/entry.py): which certificates HTTPS uses."""
import importlib.util
import os
import ssl
import sys
from pathlib import Path

import pytest

ENTRY = Path(__file__).resolve().parents[1] / "packaging/engine/entry.py"


@pytest.fixture
def entry(monkeypatch):
    spec = importlib.util.spec_from_file_location("engine_entry", ENTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    return mod


def test_own_certificates_when_the_computer_has_none(entry, monkeypatch):
    certifi = pytest.importorskip("certifi")
    monkeypatch.setenv("SSL_CERT_FILE", "/nope")
    monkeypatch.setenv("SSL_CERT_DIR", "/nope")
    assert not ssl.create_default_context().get_ca_certs()
    entry._certificates()
    assert os.environ["SSL_CERT_FILE"] == certifi.where()
    assert ssl.create_default_context().get_ca_certs()


def test_certificates_that_exist_are_left_alone(entry, monkeypatch, tmp_path):
    mine = tmp_path / "mine.pem"
    mine.write_text("")
    monkeypatch.setenv("SSL_CERT_FILE", str(mine))
    entry._certificates()
    assert os.environ["SSL_CERT_FILE"] == str(mine)
