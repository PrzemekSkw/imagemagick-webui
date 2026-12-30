"""Shared test setup"""
import secrets

from app.core.config import settings

# The server sets this key on startup, which the tests do not run.
settings.jwt_secret = settings.jwt_secret or secrets.token_urlsafe(64)
