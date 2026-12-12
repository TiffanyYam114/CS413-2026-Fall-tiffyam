"""Deployment settings and input rules. No HTTP or database dependencies."""

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit

from .database_errors import ApiError, invalid

USERNAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{2,31}', re.ASCII)
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}', re.ASCII)
BLOCKLIST = frozenset({
    'passwordpassword', 'password123456789', '123456789012345',
    'qwertyuiopasdfgh', 'letmeinletmeinletmein', 'lambda-studio-password',
    'lambda-studio-2026', 'cs413-fall-2026-password',
})
REGISTRATION_MESSAGE = ('If this username can be registered, the account is ready. '
                        'Try signing in or choose another username.')


def is_loopback(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class AuthSettings:
    origin: str = 'http://127.0.0.1:8001'
    idle_seconds: int = 1800
    absolute_seconds: int = 43200
    csrf_seconds: int = 900
    memory_kib: int = 19456
    time_cost: int = 2
    parallelism: int = 1

    def __post_init__(self):
        url = urlsplit(self.origin)
        if (url.scheme not in {'http', 'https'} or not url.hostname
                or url.username is not None or url.password is not None
                or url.path or url.query or url.fragment
                or self.origin != f'{url.scheme}://{url.netloc}'
                or url.netloc != url.netloc.lower()):
            raise ValueError('APP_ORIGIN must be one exact HTTP(S) origin without a path.')
        # Force port validation even when there is no request yet.
        _ = url.port
        if url.scheme == 'http' and not is_loopback(url.hostname):
            raise ValueError('HTTP is allowed only on loopback. Use HTTPS otherwise.')
        for value in (self.idle_seconds, self.absolute_seconds, self.csrf_seconds):
            if type(value) is not int or not 1 <= value <= 604800:
                raise ValueError('Session and CSRF lifetimes must be 1 to 604800 seconds.')
        if not 19456 <= self.memory_kib <= 262144 or not 2 <= self.time_cost <= 10 or not 1 <= self.parallelism <= 8:
            raise ValueError('Argon2 parameters are outside the supported safe bounds.')

    @property
    def secure(self):
        return self.origin.startswith('https://')

    @property
    def session_cookie(self):
        return '__Host-lambda_session' if self.secure else 'lambda_session'

    @property
    def context_cookie(self):
        return '__Host-lambda_csrf_context' if self.secure else 'lambda_csrf_context'

    @classmethod
    def from_env(cls):
        return cls(
            origin=os.environ.get('APP_ORIGIN', 'http://127.0.0.1:8001'),
            idle_seconds=int(os.environ.get('SESSION_IDLE_SECONDS', '1800')),
            absolute_seconds=int(os.environ.get('SESSION_ABSOLUTE_SECONDS', '43200')),
            csrf_seconds=int(os.environ.get('CSRF_TTL_SECONDS', '900')),
            memory_kib=int(os.environ.get('ARGON2_MEMORY_KIB', '19456')),
            time_cost=int(os.environ.get('ARGON2_TIME_COST', '2')),
            parallelism=int(os.environ.get('ARGON2_PARALLELISM', '1')),
        )


def database_path():
    path = Path(os.environ.get('DATABASE_PATH', 'data/library.sqlite3'))
    return path if path.is_absolute() else Path(__file__).parent / path


def fields(body, required):
    if not isinstance(body, dict) or set(body) != set(required):
        raise invalid('Send exactly these fields: ' + ', '.join(required) + '.')
    if any(not isinstance(body[key], str) for key in required):
        raise invalid('All account fields must be strings.')
    return body


def username(value, *, login=False):
    if len(value) <= 256:
        trimmed = value.strip()
        # Validate the submitted alphabet before case normalization: Unicode
        # characters such as the Kelvin sign can lowercase to ASCII letters.
        if USERNAME.fullmatch(trimmed):
            return trimmed.lower()
    if login:
        return None
    raise invalid('Use 3 to 32 ASCII letters, digits, underscores, or hyphens; start with a letter or digit.')


def password(value, account_name):
    if len(value) > 256:
        raise ApiError(400, 'password_rejected', 'Use 15 to 256 Unicode characters.')
    value = unicodedata.normalize('NFC', value)
    if not 15 <= len(value) <= 256:
        raise ApiError(400, 'password_rejected', 'Use 15 to 256 Unicode characters.')
    if value.casefold() in BLOCKLIST or value.casefold() == account_name * 3:
        raise ApiError(400, 'password_rejected', 'Choose a less common password. Try a longer phrase with unrelated words.')
    return value


def login_password(value):
    if not 1 <= len(value) <= 256:
        return None
    normalized = unicodedata.normalize('NFC', value)
    return normalized if 1 <= len(normalized) <= 256 else None
