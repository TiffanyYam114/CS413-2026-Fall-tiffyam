"""Server-side password, session, CSRF, and throttling rules; no Flask imports."""

from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import math
from secrets import token_urlsafe
from threading import RLock
import time

from .auth_policy import REGISTRATION_MESSAGE, TOKEN, fields, login_password, password, username
from .database_errors import ApiError
from .passwords import Passwords


def digest(value):
    return sha256(value.encode('ascii')).hexdigest()


def authentication_required():
    return ApiError(401, 'authentication_required', 'Sign in to continue.')


def csrf_failed():
    return ApiError(403, 'csrf_failed', 'Request verification failed. Refresh your sign-in context and try again.')


def credentials_failed(change=False):
    message = ('The current password could not be verified.' if change
               else 'Sign-in failed. Check your username and password.')
    return ApiError(401, 'invalid_credentials', message)


def limited(seconds):
    return ApiError(429, 'rate_limited', 'Too many attempts. Wait before trying again.',
                    headers={'Retry-After': str(max(1, math.ceil(seconds)))})


@dataclass(repr=False)
class Session:
    key: str
    account_id: str
    created: float
    last_activity: float
    expires: float
    csrf_hash: str
    csrf_expires: float
    revoked: bool = False


@dataclass(repr=False)
class AnonymousContext:
    csrf_hash: str
    expires: float


@dataclass(repr=False)
class LoginGrant:
    account: dict
    cookie: str
    csrf_token: str


class Throttle:
    """Fixed windows and bounded delays. Rejected requests never extend a window."""

    MAX_KEYS = 10000

    def __init__(self, clock):
        self.clock = clock
        self.lock = RLock()
        self.windows = {}
        self.failures = {}

    def _prune(self):
        now = self.clock()
        for mapping in (self.windows, self.failures):
            for key, entry in list(mapping.items()):
                if now >= entry[0]:
                    del mapping[key]

    def attempt(self, key, count, seconds):
        with self.lock:
            self._prune()
            now = self.clock()
            entry = self.windows.get(key)
            if entry is None:
                if len(self.windows) >= self.MAX_KEYS:
                    raise limited(60)
                entry = self.windows[key] = [now + seconds, 0]
            if entry[1] >= count:
                raise limited(entry[0] - now)
            entry[1] += 1

    def delay(self, key):
        with self.lock:
            self._prune()
            entry = self.failures.get(key)
            if entry is None:
                if len(self.failures) >= self.MAX_KEYS:
                    raise limited(60)
                return 0
            return 2 if entry[1] >= 10 else 1 if entry[1] >= 5 else 0

    def failed(self, key):
        with self.lock:
            self._prune()
            if key not in self.failures:
                if len(self.failures) >= self.MAX_KEYS:
                    raise limited(60)
                self.failures[key] = [self.clock() + 60, 0]
            self.failures[key][1] = min(10, self.failures[key][1] + 1)

    def success(self, key):
        with self.lock:
            self.failures.pop(key, None)


class AuthService:
    MAX_SESSIONS = 10000
    MAX_CONTEXTS = 10000

    def __init__(self, accounts, settings, *, clock=time.monotonic, sleeper=time.sleep):
        self.accounts = accounts
        self.settings = settings
        self.clock = clock
        self.sleeper = sleeper
        self.passwords = Passwords(settings)
        self.lock = RLock()
        self.sessions = {}
        self.contexts = {}
        self.throttle = Throttle(clock)

    def _prune(self):
        now = self.clock()
        for key, session in list(self.sessions.items()):
            if session.revoked or now >= session.expires or now - session.last_activity >= self.settings.idle_seconds:
                session.revoked = True
                del self.sessions[key]
        for key, context in list(self.contexts.items()):
            if now >= context.expires:
                del self.contexts[key]

    def _live(self, session):
        self._prune()
        if session is None or self.sessions.get(session.key) is not session or session.revoked:
            raise authentication_required()
        return session

    def authenticate(self, raw, *, required=True):
        with self.lock:
            self._prune()
            session = self.sessions.get(digest(raw)) if raw and TOKEN.fullmatch(raw) else None
            if session is not None:
                account = self.accounts.account_by_id(session.account_id)
                if account is None or account['disabled']:
                    self._revoke(session)
                    session = None
                else:
                    session.last_activity = self.clock()
            if required and session is None:
                raise authentication_required()
            return session

    def _revoke(self, session):
        session.revoked = True
        self.sessions.pop(session.key, None)

    @staticmethod
    def public_account(account):
        return {'id': account['id'], 'username': account['username']}

    def me(self, session):
        with self.lock:
            self._live(session)
            account = self.accounts.account_by_id(session.account_id)
            if account is None or account['disabled']:
                self._revoke(session)
                raise authentication_required()
            return self.public_account(account)

    def bootstrap(self, session, old_context):
        with self.lock:
            self._prune()
            token = token_urlsafe(32)
            if session is not None:
                self._live(session)
                session.csrf_hash = digest(token)
                session.csrf_expires = min(self.clock() + self.settings.csrf_seconds, session.expires)
                return token, None
            self.discard_context(old_context)
            if len(self.contexts) >= self.MAX_CONTEXTS:
                raise limited(self.settings.csrf_seconds)
            raw = token_urlsafe(32)
            self.contexts[digest(raw)] = AnonymousContext(digest(token), self.clock() + self.settings.csrf_seconds)
            return token, raw

    def discard_context(self, raw):
        with self.lock:
            if raw and TOKEN.fullmatch(raw):
                self.contexts.pop(digest(raw), None)

    def check_csrf(self, session, raw_context, token):
        with self.lock:
            self._prune()
            if not token or not TOKEN.fullmatch(token):
                raise csrf_failed()
            if session is not None:
                self._live(session)
                expected, expiry = session.csrf_hash, session.csrf_expires
            else:
                context = self.contexts.get(digest(raw_context)) if raw_context and TOKEN.fullmatch(raw_context) else None
                if context is None:
                    raise csrf_failed()
                expected, expiry = context.csrf_hash, context.expires
            if self.clock() >= expiry or not compare_digest(digest(token), expected):
                raise csrf_failed()

    def register(self, body, peer):
        self.throttle.attempt(('register-network', peer), 5, 600)
        fields(body, ('username', 'password'))
        name = username(body['username'])
        self.throttle.attempt(('register-account', name), 5, 600)
        value = password(body['password'], name)
        # Always hash, even for duplicate usernames. This is not a fast existence check.
        encoded = self.passwords.hash(value)
        self.accounts.register(name, encoded)
        return {'message': REGISTRATION_MESSAGE}

    def _issue(self, account):
        self._prune()
        if len(self.sessions) >= self.MAX_SESSIONS:
            raise limited(self.settings.idle_seconds)
        raw, token = token_urlsafe(32), token_urlsafe(32)
        now = self.clock()
        key = digest(raw)
        self.sessions[key] = Session(key, account['id'], now, now,
                                     now + self.settings.absolute_seconds, digest(token),
                                     now + min(self.settings.csrf_seconds, self.settings.absolute_seconds))
        return LoginGrant(self.public_account(account), raw, token)

    def login(self, body, peer, old_session, old_context):
        self.throttle.attempt(('login-network', peer), 20, 60)
        fields(body, ('username', 'password'))
        name = username(body['username'], login=True)
        failure_key = ('login-account', name or '<invalid>')
        delay = self.throttle.delay(failure_key)
        if delay:
            self.sleeper(delay)
        with self.lock:
            # Serialize login and password change so an old verifier cannot mint
            # a session after a concurrent password change has revoked sessions.
            account = self.accounts.account_by_name(name) if name else None
            value = login_password(body['password'])
            matched = value is not None and self.passwords.verify(
                account['password_hash'] if account else self.passwords.dummy, value)
            if not matched or account is None or account['disabled']:
                self.throttle.failed(failure_key)
                raise credentials_failed()
            if self.passwords.needs_upgrade(account['password_hash']):
                self.accounts.change_password(account['id'], self.passwords.upgrade(account['password_hash'], value))
            self.throttle.success(failure_key)
            if old_session is not None:
                self._revoke(old_session)
            self.discard_context(old_context)
            return self._issue(account)

    def logout(self, session, old_context):
        with self.lock:
            self._live(session)
            self._revoke(session)
            self.discard_context(old_context)

    def change_password(self, session, body, peer):
        self.throttle.attempt(('password-network', peer), 10, 60)
        fields(body, ('current_password', 'new_password'))
        failure_key = ('password-account', session.account_id)
        delay = self.throttle.delay(failure_key)
        if delay:
            self.sleeper(delay)
        with self.lock:
            self._live(session)
            account = self.accounts.account_by_id(session.account_id)
            if account is None or account['disabled']:
                raise authentication_required()
            value = login_password(body['current_password'])
            if value is None or not self.passwords.verify(account['password_hash'], value):
                self.throttle.failed(failure_key)
                raise credentials_failed(change=True)
            new_value = password(body['new_password'], account['username'])
            encoded = self.passwords.hash(new_value)
            try:
                self.accounts.change_password(account['id'], encoded)
            except Exception:
                # A commit failure can be ambiguous; revoke conservatively.
                self.revoke_account(account['id'])
                raise
            for other in list(self.sessions.values()):
                if other.account_id == account['id']:
                    self._revoke(other)
            self.throttle.success(failure_key)
            return self._issue(account)

    def revoke_account(self, account_id):
        with self.lock:
            for session in list(self.sessions.values()):
                if session.account_id == account_id:
                    self._revoke(session)
