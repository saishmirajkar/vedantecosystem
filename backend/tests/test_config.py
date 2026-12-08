import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_production_refuses_dev_secrets_and_demo_mode():
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(environment="production", _env_file=None)
    strong = dict(secret_key="s" * 40, payment_webhook_secret="w" * 32)
    with pytest.raises(ValidationError, match="DEMO_MODE"):
        Settings(environment="production", demo_mode=True, _env_file=None, **strong)
    assert Settings(environment="production", _env_file=None, **strong).is_production


def test_development_allows_defaults():
    assert Settings(environment="development", _env_file=None).secret_key


def test_cors_origins_accept_comma_separated_and_json(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test")
    assert Settings(_env_file=None).cors_origins == ["http://a.test", "http://b.test"]
    monkeypatch.setenv("CORS_ORIGINS", '["http://c.test"]')
    assert Settings(_env_file=None).cors_origins == ["http://c.test"]
