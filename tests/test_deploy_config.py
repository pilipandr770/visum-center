"""Прод-конфиги должны включать режим production той же переменной, что читает app/config.py."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_sets_app_env_prod():
    assert "APP_ENV=prod" in (ROOT / "Dockerfile").read_text()


def test_env_example_sets_app_env_prod():
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert "APP_ENV=prod" in lines
