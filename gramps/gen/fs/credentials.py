#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Endpoint-scoped native credential storage without plaintext write fallback."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import ast
import configparser
from dataclasses import dataclass, field
import hashlib
from importlib import import_module
import os
from pathlib import Path
import sys
import tempfile
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import UnavailableError, ValidationError
from gramps.gen.utils.configmanager import ConfigManager

_ = glocale.translation.gettext
LEGACY_KEY = "familysearch.middleware.access-code"
STORE_KEY = "familysearch.middleware.credential-id"
ENDPOINT_KEY = "familysearch.middleware.credential-endpoint"
BASE_KEY = "familysearch.middleware.base-url"


# -------------------------------------------------------------------------
# AccessCode
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class AccessCode:
    """Keep the credential out of representations, status text and diagnostics."""

    value: str = field(default="", repr=False)
    source: str = "missing"
    warning: str = ""


def endpoint_identity(value: str) -> str:
    """Canonicalise the storage scope without accepting credentials in a URL."""
    try:
        url = urlsplit(value.strip())
        host = (url.hostname or "").lower().encode("idna").decode("ascii")
        if (
            not host
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.scheme not in ("http", "https")
            or (url.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"))
        ):
            raise ValueError
        port = url.port
        authority = "[%s]" % host if ":" in host else host
        if port and port != (443 if url.scheme == "https" else 80):
            authority += ":%s" % port
        return urlunsplit((url.scheme, authority, url.path.rstrip("/"), "", ""))
    except (ValueError, UnicodeError):
        raise ValidationError(
            _(
                "Use an HTTPS middleware URL without account details, a query or a fragment."
            )
        ) from None


def native_backend() -> Any:
    """Instantiate only an OS-backed keyring, ignoring configured fallback plugins."""
    backends = {
        "win32": ("keyring.backends.Windows", "WinVaultKeyring"),
        "darwin": ("keyring.backends.macOS", "Keyring"),
        "linux": ("keyring.backends.SecretService", "Keyring"),
    }
    try:
        module, name = backends[sys.platform]
        backend = getattr(import_module(module), name)()
        if backend.priority <= 0:
            raise ValueError
        if sys.platform == "win32":
            backend.persist = "local machine"
        return backend
    except Exception:
        raise UnavailableError(
            _(
                "The operating system credential store is unavailable. Install keyring support and unlock your keychain, then try again."
            )
        ) from None


def service_name(endpoint: str, credential_id: str) -> str:
    """Keep the credential namespace separate for every middleware endpoint."""
    return (
        "org.gramps-project.Gramps/FamilySearch/"
        + hashlib.sha256(endpoint.encode()).hexdigest()
        + "/"
        + credential_id
    )


def setting(configuration: ConfigManager, key: str) -> str:
    """Read optional authentication settings consistently with legacy sessions."""
    try:
        return str(configuration.get(key) or "")
    except AttributeError:
        return ""


def resolve_access_code(configuration: ConfigManager = config) -> AccessCode:
    """Resolve environment, endpoint-bound secure storage, then retained legacy data."""
    override = os.environ.get("GRAMPS_FS_FOUNDATION_ACCESS_CODE", "").strip()
    if override:
        return AccessCode(override, "environment")
    configured_url = str(configuration.get(BASE_KEY) or "")
    effective_url = (
        os.environ.get("GRAMPS_FS_FOUNDATION_BASE_URL", "").strip() or configured_url
    )
    try:
        endpoint = endpoint_identity(effective_url)
    except ValidationError:
        return AccessCode(
            warning=_("Configure a valid middleware URL before using its access code.")
        )
    credential_id = configuration.get(STORE_KEY)
    if credential_id:
        if endpoint != configuration.get(ENDPOINT_KEY):
            return AccessCode(
                warning=_(
                    "The saved access code belongs to a different middleware endpoint."
                )
            )
        try:
            value = native_backend().get_password(
                service_name(endpoint, credential_id), "access-code"
            )
        except Exception:
            return AccessCode(
                warning=_(
                    "Unlock the operating system credential store to use the saved access code."
                )
            )
        if value:
            return AccessCode(value, "secure")
        return AccessCode(
            warning=_(
                "The saved access code is missing from this computer's credential store. Enter it again in Integrations."
            )
        )
    legacy = str(configuration.get(LEGACY_KEY) or "").strip()
    if legacy:
        try:
            bound_endpoint = configuration.get(ENDPOINT_KEY)
            if not bound_endpoint:
                bind_legacy_endpoint(configuration)
                bound_endpoint = configuration.get(ENDPOINT_KEY)
            if endpoint != bound_endpoint:
                return AccessCode(
                    warning=_(
                        "The environment selects a different middleware endpoint. Supply its own access code."
                    )
                )
        except ValidationError:
            return AccessCode()
        return AccessCode(
            legacy,
            "legacy",
            _(
                "An older access code remains in the settings file. Move it to secure storage in Integrations."
            ),
        )
    return AccessCode()


def bind_legacy_endpoint(configuration: ConfigManager = config) -> None:
    """Remember legacy ownership before Preferences can change its endpoint."""
    if (
        configuration.get(LEGACY_KEY)
        and not configuration.get(STORE_KEY)
        and not configuration.get(ENDPOINT_KEY)
    ):
        try:
            endpoint = endpoint_identity(str(configuration.get(BASE_KEY) or ""))
        except ValidationError:
            return
        configuration.set(ENDPOINT_KEY, endpoint)


def store_access_code(
    value: str, configuration: ConfigManager = config, *, migrate: bool = False
) -> None:
    """Verify OS storage and atomically replace configuration before retiring plaintext."""
    value = value.strip()
    if not value:
        raise ValidationError(_("Enter an access code to save."))
    endpoint = endpoint_identity(str(configuration.get(BASE_KEY) or ""))
    if migrate and configuration.get(ENDPOINT_KEY) != endpoint:
        raise ValidationError(
            _(
                "Restore the original middleware URL before moving its existing access code. Enter a new code for a different endpoint."
            )
        )
    override_url = os.environ.get("GRAMPS_FS_FOUNDATION_BASE_URL", "").strip()
    if override_url and endpoint_identity(override_url) != endpoint:
        raise ValidationError(
            _(
                "The environment selects a different middleware endpoint. Align it with Integrations before saving an access code."
            )
        )
    if not configuration.filename:
        raise UnavailableError(_("The settings file location is unavailable."))
    target = Path(configuration.filename)
    backend = native_backend()
    credential_id = uuid4().hex
    service = service_name(endpoint, credential_id)
    old_values = {
        key: configuration.get(key) for key in (STORE_KEY, ENDPOINT_KEY, LEGACY_KEY)
    }
    temporary: Path | None = None
    try:
        backend.set_password(service, "access-code", value)
        if backend.get_password(service, "access-code") != value:
            raise UnavailableError(
                _("The credential store did not verify the saved access code.")
            )
        configuration.set(STORE_KEY, credential_id)
        configuration.set(ENDPOINT_KEY, endpoint)
        configuration.set(LEGACY_KEY, "")
        descriptor, filename = tempfile.mkstemp(
            prefix=".gramps-credentials-", suffix=".ini", dir=target.parent
        )
        os.close(descriptor)
        temporary = Path(filename)
        configuration.save(str(temporary))
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(temporary, encoding="utf-8")
        # ConfigManager comments out default values and swallows I/O errors.
        for key, expected in ((STORE_KEY, credential_id), (ENDPOINT_KEY, endpoint)):
            section, setting = key.split(".", 1)
            if ast.literal_eval(parser.get(section, setting)) != expected:
                raise ValueError
        section, setting = LEGACY_KEY.split(".", 1)
        if ast.literal_eval(parser.get(section, setting, fallback="''")):
            raise ValueError
        # Windows _commit requires a writable handle even after save() closed it.
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        temporary = None
    except Exception:
        for key, old_value in old_values.items():
            configuration.set(key, old_value)
        try:
            backend.delete_password(service, "access-code")
        except Exception:
            pass
        raise UnavailableError(
            _(
                "The access code could not be saved securely. Existing credentials and settings have been retained."
            )
        ) from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def configuration_identity(configuration: ConfigManager = config) -> tuple[str, ...]:
    """Detect authentication setting changes without retaining another plaintext copy."""
    pairs = (
        ("familysearch.server", "GRAMPS_FS_SERVER"),
        ("familysearch.app-key", "GRAMPS_FS_APP_KEY"),
        ("familysearch.redirect", "GRAMPS_FS_REDIRECT"),
        ("familysearch.auth-provider", "GRAMPS_FS_AUTH_PROVIDER"),
        (BASE_KEY, "GRAMPS_FS_FOUNDATION_BASE_URL"),
        ("familysearch.scope", "GRAMPS_FS_OAUTH_SCOPE"),
        ("familysearch.env", "GRAMPS_FS_ENV"),
        ("familysearch.beta.app_key", "GRAMPS_FS_BETA_APP_KEY"),
        ("familysearch.beta.redirect", "GRAMPS_FS_BETA_REDIRECT"),
        ("familysearch.prod.app_key", "GRAMPS_FS_PROD_APP_KEY"),
        ("familysearch.prod.redirect", "GRAMPS_FS_PROD_REDIRECT"),
    )
    values = [
        os.environ.get(env, "").strip() or setting(configuration, key)
        for key, env in pairs
    ]
    values.extend(
        (
            str(configuration.get("familysearch.enable")),
            os.environ.get("GRAMPS_FS_ENABLE_DIRECT", ""),
        )
    )
    values.extend(
        (
            setting(configuration, STORE_KEY),
            setting(configuration, ENDPOINT_KEY),
            setting(configuration, LEGACY_KEY),
            os.environ.get("GRAMPS_FS_FOUNDATION_ACCESS_CODE", "").strip(),
        )
    )
    return tuple(hashlib.sha256(value.encode()).hexdigest() for value in values)


# Preferences imports this boundary before binding any editable endpoint fields.
# Only ownership metadata is added; the existing code is neither moved nor erased.
bind_legacy_endpoint()
