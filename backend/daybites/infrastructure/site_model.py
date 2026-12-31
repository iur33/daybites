"""One site-wide model, loaded once by the single API worker."""

import base64
import json
import logging
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from ..model import ENDPOINTS, ChatModel, Provider

WEB_PROVIDERS: tuple[Provider, ...] = ("openai", "deepseek")
# Older servers only read DAYBITES_PY_KEY. Keep that name exclusive to its
# original destination, including when a deployment rolls back.
PROVIDER_KEYS: dict[Provider, str] = {
    "openai": "DAYBITES_OPENAI_API_KEY",
    "deepseek": "DAYBITES_DEEPSEEK_API_KEY",
    "paratera": "DAYBITES_PY_KEY",
}
LOG = logging.getLogger(__name__)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    provider: Provider
    model: str = Field(max_length=160, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]*$")

    def binding(self):
        return json.dumps(
            [
                "daybites/site-model/v1",
                self.provider,
                ENDPOINTS[self.provider],
                self.model,
            ]
        ).encode()


class Update(Settings):
    apiKey: SecretStr = Field(min_length=1, max_length=1024)

    @classmethod
    def from_environment(cls, *, legacy_site=False):
        provider = os.getenv("DAYBITES_PY_PROVIDER")
        # Only the old web server switch represented a specific vendor. An
        # invalid or empty selector must never send a key to a fallback host.
        if (
            legacy_site
            and provider is None
            and PROVIDER_KEYS["paratera"] in os.environ
            and all(PROVIDER_KEYS[name] not in os.environ for name in WEB_PROVIDERS)
        ):
            provider = "paratera"
            LOG.warning(
                "Legacy DAYBITES_PY_LIVE=1 selects Paratera. Set "
                "DAYBITES_PY_PROVIDER=paratera explicitly to retain this route."
            )
        try:
            return cls(
                provider=provider,
                model=os.environ["DAYBITES_PY_MODEL"],
                apiKey=os.environ[PROVIDER_KEYS[provider]],
            )
        except (KeyError, ValueError):
            raise ValueError(
                "Check DAYBITES_PY_PROVIDER, DAYBITES_PY_MODEL and the selected provider's API key."
            ) from None

    def chat_model(self):
        return ChatModel(self.model, self.apiKey, provider=self.provider)

    @property
    def voice_providers(self):
        if self.provider != "paratera":
            return []
        if os.getenv("DAYBITES_TENCENT_SECRET_ID") and os.getenv(
            "DAYBITES_TENCENT_SECRET_KEY"
        ):
            return ["tencent", "glm"]
        return ["glm"]

    @field_validator("apiKey")
    @classmethod
    def valid_key(cls, secret):
        value = secret.get_secret_value()
        if not value.isascii() or not value.isprintable() or " " in value:
            raise ValueError("invalid API key")
        return secret


def cipher(folder: Path, *, create=False):
    """Use a separate server secret. A database copy alone cannot recover the key."""
    configured = os.getenv("DAYBITES_CREDENTIAL_KEY")
    if configured is not None:
        key = base64.b64decode(configured, validate=True)
    else:
        path = folder / ".daybites-credential.key"
        if create and not path.exists():
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as f:
                f.write(AESGCM.generate_key(bit_length=256))
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("unsafe or missing key file")
        key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("invalid credential key")
    return AESGCM(key)


class SiteModel:
    """A turn receives one immutable configuration, including all its tool calls."""

    def __init__(self, store):
        self.folder = store.path.parent
        self.current = None
        self.source = "none"
        self.invalid_environment = False
        live = os.getenv("DAYBITES_PY_LIVE")
        if live is not None:
            self.source = "environment"
            if live == "1":
                try:
                    self.current = Update.from_environment(legacy_site=True)
                except ValueError as error:
                    self.invalid_environment = True
                    LOG.warning("Model disabled. %s", error)
            elif live != "0":
                self.invalid_environment = True
                LOG.warning("Model disabled. DAYBITES_PY_LIVE must be 0 or 1.")
            return
        with store.connection() as db:
            row = db.execute(
                "SELECT value FROM site_meta WHERE key='site_model'"
            ).fetchone()
        if row:
            self.source = "saved"
            try:
                record = json.loads(row[0])
                blob = base64.b64decode(record.pop("credential"), validate=True)
                meta = Settings.model_validate(record)
                key = cipher(self.folder).decrypt(blob[:12], blob[12:], meta.binding())
                self.current = Update(**record, apiKey=key.decode())
            except (
                OSError,
                InvalidTag,
                ValueError,
                AttributeError,
                TypeError,
                KeyError,
            ):
                LOG.warning(
                    "Saved site model unavailable. Restore the server key or save a new configuration."
                )

    def write(self, db, value: Update | None):
        if self.source == "environment":
            raise ValueError("environment managed")
        if value is None:
            db.execute("DELETE FROM site_meta WHERE key='site_model'")
            return
        nonce = os.urandom(12)
        encrypted = cipher(self.folder, create=True).encrypt(
            nonce, value.apiKey.get_secret_value().encode(), value.binding()
        )
        record = value.model_dump(exclude={"apiKey"})
        record["credential"] = base64.b64encode(nonce + encrypted).decode()
        db.execute(
            "INSERT INTO site_meta(key,value) VALUES('site_model',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(record),),
        )

    @property
    def available_providers(self):
        # An existing encrypted site can keep editing its original provider.
        if self.current and self.current.provider not in WEB_PROVIDERS:
            return (*WEB_PROVIDERS, self.current.provider)
        return WEB_PROVIDERS

    @property
    def provider(self):
        return self.current.provider if self.current else None

    @property
    def voice_providers(self):
        return self.current.voice_providers if self.current else []

    def status(self):
        return {
            "source": self.source,
            "provider": self.provider,
            "availableProviders": list(self.available_providers),
            "voiceProviders": self.voice_providers,
            **({"invalidEnvironment": True} if self.invalid_environment else {}),
            "model": self.current.model if self.current else "",
            "enabled": bool(self),
        }

    def __bool__(self):
        return self.current is not None

    def __call__(self):
        value = self.current
        if value is None:
            raise ValueError("no model configured")
        return value.chat_model()
