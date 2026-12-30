"""
Choice of the key that signs login tokens.

Whoever knows this key can sign in as any user, so a value that was ever
published in this repository must never be used. When JWT_SECRET is empty or
one of those values, the server creates a random key on first start and keeps it
in the database.
"""

import logging
import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.server_secret import ServerSecret

logger = logging.getLogger(__name__)

# Example values from the compose files, .env.example, the code and the docs of
# past releases. Keep old entries: existing installations still carry them.
PUBLISHED_VALUES = frozenset({
    "jwt_secret_key_change_this_in_production",
    "CHANGE_THIS_jwt_secret_production_xyz789",
    "another-strong-random-key",
    "your-jwt-secret-change-in-production",
    "your-jwt-secret-key-change-this",
    "your-other-generated-key-here",
    "CHANGE_THIS_supersecretkey_production_abc123",
    "change-this-to-random-32-character-string",
    "generate-a-strong-random-key",
    "my-production-secret",
    "new-secret-key",
    "supersecretkey_change_in_production_2024",
    "your-64-char-random-string-here",
    "your-generated-key-here",
    "your-secret-key",
    "your-secret-key-change-in-production",
    "your-super-secret-key-change-me-in-production",
    "your-super-secret-key-change-this",
    "your_secret_here",
    "<generated-64-char-hex>",
})

MIN_LENGTH = 32


async def resolve_jwt_secret(configured: str, session_maker) -> str:
    """Return the configured key if it is private, else the server's own one."""
    configured = (configured or "").strip()
    if configured and configured not in PUBLISHED_VALUES:
        if len(configured) < MIN_LENGTH:
            logger.warning(
                "JWT_SECRET is shorter than %d characters and may be guessed. "
                "Generate one with: openssl rand -hex 32", MIN_LENGTH,
            )
        return configured

    if configured:
        logger.warning(
            "JWT_SECRET is set to a published example value and is ignored. "
            "Using a random key stored in the database instead."
        )

    query = select(ServerSecret.value).where(ServerSecret.name == "jwt")
    async with session_maker() as session:
        value = (await session.execute(query)).scalar_one_or_none()
        if value is None:
            session.add(ServerSecret(name="jwt", value=secrets.token_urlsafe(64)))
            try:
                await session.commit()
            except IntegrityError:
                # Another process created it in the meantime.
                await session.rollback()
            value = (await session.execute(query)).scalar_one()
    return value
