"""Real Argon2id and SQLite; fake time/sleep only to test expiry and delays."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from argon2 import PasswordHasher, Type, extract_parameters
from flask.testing import FlaskClient

from MySolution.auth_policy import AuthSettings, BLOCKLIST
from MySolution.auth_service import digest
from MySolution.database_app import create_app
from MySolution.sqlite_store import OwnerStore

ORIGIN = 'http://127.0.0.1:8001'
PASSWORD = 'violet river paper lanterns'
NEW_PASSWORD = 'silver forest gentle sunrise'
DEFAULT = object()
LIBRARY = [
    ('POST', '/programs'), ('GET', '/programs'), ('GET', '/programs/unknown'),
    ('PUT', '/programs/unknown'), ('DELETE', '/programs/unknown'),
    ('POST', '/collections'), ('GET', '/collections'), ('GET', '/collections/unknown'),
    ('PUT', '/collections/unknown'), ('DELETE', '/collections/unknown'),
    ('POST', '/collections/unknown/cases'),
    ('PUT', '/collections/unknown/cases/unknown'),
    ('DELETE', '/collections/unknown/cases/unknown'),
]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LocalClient(FlaskClient):
    """Flask defaults cookie inspection to localhost; these tests use 127.0.0.1."""

    def get_cookie(self, key, domain='127.0.0.1', path='/'):
        return super().get_cookie(key, domain=domain, path=path)

    def set_cookie(self, key, value='', *, domain='127.0.0.1', **kwargs):
        return super().set_cookie(key, value, domain=domain, **kwargs)


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'library.sqlite3'
        self.clock = Clock()
        self.delays = []
        self.app = create_app(self.path, clock=self.clock, sleeper=self.delays.append)
        self.addCleanup(self.app.extensions['sqlite_database'].close)
        self.app.test_client_class = LocalClient
        self.client = self.app.test_client()
        self.tokens = {}
        self.auth = self.app.extensions['auth_service']

    def send(self, method, path, body=DEFAULT, *, client=None, token=DEFAULT,
             origin=ORIGIN, peer='127.0.0.1', headers=None, **kwargs):
        client = client or self.client
        hdr = dict(headers or {})
        if origin is not None:
            hdr['Origin'] = origin
        if token is DEFAULT:
            token = self.tokens.get(client)
        if token is not None:
            hdr['X-CSRF-Token'] = token
        if body is not DEFAULT:
            if body is None:
                kwargs.update(data='null', content_type='application/json')
            else:
                kwargs['json'] = body
        return client.open('/api/v1' + path, method=method, headers=hdr,
                           base_url=ORIGIN, environ_overrides={'REMOTE_ADDR': peer}, **kwargs)

    def assert_status(self, response, status, code=None):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('Location', response.headers) if status >= 400 else None
        if code:
            self.assertEqual(response.json['error']['code'], code)
        return response.json if response.data else None

    def bootstrap(self, client=None):
        client = client or self.client
        response = self.send('GET', '/auth/csrf', client=client)
        self.assert_status(response, 200)
        self.tokens[client] = response.json['csrf_token']
        return response

    def register(self, name='alice', password=PASSWORD, client=None):
        client = client or self.client
        self.bootstrap(client)
        result = self.send('POST', '/auth/register', {'username': name, 'password': password}, client=client)
        self.assert_status(result, 200)
        return result

    def login(self, name='alice', password=PASSWORD, client=None):
        client = client or self.client
        self.bootstrap(client)
        result = self.send('POST', '/auth/login', {'username': name, 'password': password}, client=client)
        self.assert_status(result, 200)
        self.tokens[client] = result.json['csrf_token']
        return result

    def signed_in(self, name='alice', password=PASSWORD, client=None):
        self.register(name, password, client)
        return self.login(name, password, client)

    def program(self, name='Answer', client=None):
        result = self.send('POST', '/programs', {'name': name, 'source': '40 + 2'}, client=client)
        self.assert_status(result, 201)
        return result.json['program']

    def collection(self, client=None):
        result = self.send('POST', '/collections', {'name': 'Checks'}, client=client)
        self.assert_status(result, 201)
        return result.json['collection']

    def alter_hash(self, encoded):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as c:
            c.execute('UPDATE accounts SET password_hash=? WHERE username=?', (encoded, 'alice'))

    def test_registration_normalization_duplicate_and_no_auto_login(self):
        first = self.register(' Alice ')
        second = self.send('POST', '/auth/register', {'username': 'ALICE', 'password': NEW_PASSWORD})
        self.assertEqual(first.json, self.assert_status(second, 200))
        self.assertNotIn('Set-Cookie', first.headers)
        self.assert_status(self.send('GET', '/auth/me'), 401)
        account = self.login(' ALIce ').json['account']
        self.assertEqual(account['username'], 'alice')
        self.assertNotEqual(account['id'], 'alice')
        with closing(sqlite3.connect(self.path, isolation_level=None)) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 1)

    def test_username_rules(self):
        self.bootstrap()
        for index, name in enumerate(['ab', '_alice', 'álïce', 'a' * 33, 'a' * 257, 'ali ce', '\u212aate']):
            with self.subTest(name=name):
                r = self.send('POST', '/auth/register', {'username': name, 'password': PASSWORD}, peer=f'127.0.0.{index + 2}')
                self.assert_status(r, 400, 'invalid_request')

    def test_nonascii_username_cannot_alias_an_ascii_account_at_login(self):
        self.register('kate')
        self.bootstrap()
        result = self.send('POST', '/auth/login', {'username': '\u212aate', 'password': PASSWORD})
        self.assert_status(result, 401, 'invalid_credentials')
        self.login('KATE')

    def test_password_length_unicode_spaces_and_nfc(self):
        self.bootstrap()
        for index, value in enumerate(['x' * 14, 'x' * 257, 'e\u0301' * 14]):
            r = self.send('POST', '/auth/register', {'username': 'short' + str(index), 'password': value})
            self.assert_status(r, 400, 'password_rejected')
        decomposed = ' e\u0301 ' + '樹' * 12 + ' '
        self.register('unicode', decomposed)
        self.login('unicode', ' é ' + '樹' * 12 + ' ')
        # Raw and normalized boundaries, including Unicode rather than byte length.
        other = self.app.test_client()
        self.register('maxpass', '樹' * 256, other)
        self.login('maxpass', '樹' * 256, other)

    def test_password_minimum_and_no_composition_rules(self):
        self.signed_in(password='a' * 15)

    def test_every_blocklisted_and_context_password_is_rejected(self):
        self.bootstrap()
        for index, value in enumerate([*BLOCKLIST, 'alice' * 3]):
            r = self.send('POST', '/auth/register', {'username': 'alice', 'password': value.upper()}, peer=f'127.1.0.{index + 1}')
            # Account limit also applies; use a new 10-minute window each time.
            self.assert_status(r, 400, 'password_rejected')
            self.clock.now += 601
            self.bootstrap()

    def test_wrong_unknown_disabled_and_malformed_hash_have_equivalent_login_errors(self):
        self.register()
        replies = []
        for name in ['alice', 'unknown']:
            r = self.send('POST', '/auth/login', {'username': name, 'password': NEW_PASSWORD})
            replies.append(self.assert_status(r, 401, 'invalid_credentials'))
        self.alter_hash('$argon2id$v=19$m=999999999,t=2,p=1$bad$bad')
        replies.append(self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 401))
        self.alter_hash('not a password verifier')
        replies.append(self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 401))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as c:
            c.execute('UPDATE accounts SET disabled=1')
        replies.append(self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 401))
        self.assertTrue(all(reply == replies[0] for reply in replies))

    def test_login_oversized_or_empty_password_is_not_hashed(self):
        self.register()
        with patch.object(self.auth.passwords, 'verify', side_effect=AssertionError('must not hash')):
            for value in ['', 'x' * 257, '\u0344' * 256]:
                self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': value}), 401, 'invalid_credentials')

    def test_registration_oversized_password_is_not_hashed(self):
        self.bootstrap()
        with patch.object(self.auth.passwords, 'hash', side_effect=AssertionError('must not hash')):
            self.assert_status(self.send('POST', '/auth/register', {'username': 'alice', 'password': 'x' * 257}), 400, 'password_rejected')

    def test_hash_parameters_salts_and_upgrade(self):
        self.register()
        self.register('bravo')
        with closing(sqlite3.connect(self.path, isolation_level=None)) as c:
            hashes = [row[0] for row in c.execute('SELECT password_hash FROM accounts')]
        self.assertNotEqual(*hashes)
        for encoded in hashes:
            p = extract_parameters(encoded)
            self.assertEqual(p.type, Type.ID)
            self.assertGreaterEqual(p.memory_cost, 19456)
            self.assertGreaterEqual(p.time_cost, 2)
            self.assertEqual(p.parallelism, 1)
            self.assertNotIn(PASSWORD, encoded)
        weak = PasswordHasher(memory_cost=8192, time_cost=1, parallelism=1).hash(PASSWORD)
        self.alter_hash(weak)
        self.login()
        upgraded = self.app.extensions['sqlite_database'].account_by_name('alice')['password_hash']
        self.assertGreaterEqual(extract_parameters(upgraded).memory_cost, 19456)
        self.assertTrue(self.auth.passwords.verify(upgraded, PASSWORD))

    def test_hash_upgrade_keeps_stronger_existing_parameters(self):
        self.register()
        mixed = PasswordHasher(memory_cost=24576, time_cost=1, parallelism=1).hash(PASSWORD)
        self.alter_hash(mixed)
        self.login()
        p = extract_parameters(self.auth.accounts.account_by_name('alice')['password_hash'])
        self.assertGreaterEqual(p.memory_cost, 24576)
        self.assertGreaterEqual(p.time_cost, 2)

    def test_disabling_account_invalidates_an_existing_session(self):
        self.signed_in()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as c:
            c.execute('UPDATE accounts SET disabled=1 WHERE username=?', ('alice',))
        self.assert_status(self.send('GET', '/auth/me'), 401)

    def test_password_whitespace_is_preserved(self):
        value = ' ' + PASSWORD + ' '
        self.register(password=value)
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 401)
        self.login(password=value)

    def test_unknown_fields_and_wrong_types_rejected(self):
        self.bootstrap()
        for body in [{'username': 'alice', 'password': PASSWORD, 'owner_id': 'victim'},
                     {'username': 'alice', 'password': 123}, [], None]:
            self.assert_status(self.send('POST', '/auth/register', body), 400)

    def test_cookie_flags_and_session_only_stores_verifiers(self):
        response = self.signed_in()
        cookie = self.client.get_cookie('lambda_session').value
        header = response.headers.getlist('Set-Cookie')[0]
        self.assertIn('HttpOnly', header)
        self.assertIn('SameSite=Lax', header)
        self.assertIn('Path=/', header)
        self.assertNotIn('Domain=', header)
        self.assertNotIn('Secure', header)
        self.assertEqual(len(cookie), 43)
        self.assertNotIn(cookie, response.get_data(as_text=True))
        self.assertIn(digest(cookie), self.auth.sessions)
        self.assertNotIn(cookie, repr(vars(self.auth.sessions[digest(cookie)])))
        token = response.json['csrf_token']
        self.assertNotIn(token, repr(vars(self.auth.sessions[digest(cookie)])))

    def test_https_cookie_host_prefix_and_secure(self):
        settings = AuthSettings(origin='https://studio.example.test')
        app = create_app(Path(self.tmp.name) / 'secure.sqlite3', settings)
        self.addCleanup(app.extensions['sqlite_database'].close)
        c = app.test_client()
        origin = settings.origin
        def call(method, path, **kwargs):
            return c.open('/api/v1/auth/' + path, method=method, base_url=origin, **kwargs)
        r = call('GET', 'csrf', headers={'Origin': origin})
        self.assertIn('__Host-lambda_csrf_context=', r.headers['Set-Cookie'])
        headers = {'Origin': origin, 'X-CSRF-Token': r.json['csrf_token']}
        self.assertEqual(call('POST', 'register', json={'username': 'alice', 'password': PASSWORD}, headers=headers).status_code, 200)
        r = call('POST', 'login', json={'username': 'alice', 'password': PASSWORD}, headers=headers)
        self.assertEqual(r.status_code, 200)
        for cookie in r.headers.getlist('Set-Cookie'):
            self.assertIn('Secure', cookie)
            self.assertIn('HttpOnly', cookie)
            self.assertIn('Path=/', cookie)
            self.assertNotIn('Domain=', cookie)
        self.assertIsNotNone(c.get_cookie('__Host-lambda_session', domain='studio.example.test'))
        self.assertEqual(c.get('/api/v1/auth/me', base_url='http://studio.example.test').status_code, 400)

    def test_nonloopback_http_and_bad_settings_fail_at_startup(self):
        for origin in ['http://example.test', 'http://0.0.0.0:8001', 'http://127.0.0.1:8001/path',
                       'https://name:secret@example.test', 'http://127.0.0.1:8001/']:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                AuthSettings(origin=origin)
        with self.assertRaises(ValueError):
            AuthSettings(memory_kib=1024)

    def test_sign_in_rotates_session_and_invalidates_previous_context(self):
        self.signed_in()
        old_cookie = self.client.get_cookie('lambda_session').value
        old_token = self.tokens[self.client]
        # Login also works with the current session's token and rotates it.
        r = self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD})
        self.assert_status(r, 200)
        self.tokens[self.client] = r.json['csrf_token']
        self.assertNotEqual(old_cookie, self.client.get_cookie('lambda_session').value)
        replay = self.app.test_client()
        replay.set_cookie('lambda_session', old_cookie)
        self.assert_status(self.send('GET', '/auth/me', client=replay), 401)
        self.assert_status(self.send('POST', '/programs', {'name': 'x', 'source': '1'}, token=old_token), 403)

    def test_anonymous_context_cannot_be_replayed_after_login(self):
        self.register()
        context = self.client.get_cookie('lambda_csrf_context').value
        token = self.tokens[self.client]
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 200)
        replay = self.app.test_client()
        replay.set_cookie('lambda_csrf_context', context)
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}, client=replay, token=token), 403)

    def test_idle_expiry(self):
        self.signed_in()
        self.clock.now += 1800
        self.assert_status(self.send('GET', '/auth/me'), 401, 'authentication_required')

    def test_activity_extends_idle_but_not_absolute_lifetime(self):
        self.signed_in()
        start = self.clock.now
        for _ in range(43):
            self.clock.now += 1000
            self.assert_status(self.send('GET', '/auth/me'), 200)
        self.clock.now = start + 43200
        self.assert_status(self.send('GET', '/auth/me'), 401)

    def test_missing_malformed_unknown_and_duplicate_session_cookie(self):
        self.assert_status(self.send('GET', '/auth/me'), 401)
        for value in ['bad!', 'A' * 43, 'short']:
            self.client.set_cookie('lambda_session', value)
            self.assert_status(self.send('GET', '/auth/me'), 401)
        c = self.app.test_client(use_cookies=False)
        self.assert_status(self.send('GET', '/auth/me', client=c,
                                    headers={'Cookie': 'lambda_session=' + 'A' * 43 + '; lambda_session=' + 'B' * 43}), 401)

    def test_logout_revokes_replayed_cookie_and_clears_cookie(self):
        self.signed_in()
        old = self.client.get_cookie('lambda_session').value
        r = self.send('POST', '/auth/logout')
        self.assert_status(r, 204)
        self.assertNotIn('Content-Type', r.headers)
        self.assertIsNone(self.client.get_cookie('lambda_session'))
        self.client.set_cookie('lambda_session', old)
        self.assert_status(self.send('GET', '/auth/me'), 401)

    def test_password_change_rotates_and_revokes_all_old_sessions(self):
        self.signed_in()
        second = self.app.test_client()
        self.login(client=second)
        old_cookie = self.client.get_cookie('lambda_session').value
        old_token = self.tokens[self.client]
        r = self.send('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
        self.assert_status(r, 200)
        self.tokens[self.client] = r.json['csrf_token']
        self.assertNotEqual(old_cookie, self.client.get_cookie('lambda_session').value)
        self.assert_status(self.send('GET', '/auth/me', client=second), 401)
        self.assert_status(self.send('POST', '/programs', {'name': 'x', 'source': '1'}, token=old_token), 403)
        self.bootstrap(second)
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}, client=second), 401)
        self.login(password=NEW_PASSWORD, client=second)

    def test_password_change_checks_current_password_and_new_policy(self):
        self.signed_in()
        self.assert_status(self.send('PUT', '/auth/password', {'current_password': 'wrong', 'new_password': NEW_PASSWORD}), 401, 'invalid_credentials')
        self.assert_status(self.send('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': 'short'}), 400, 'password_rejected')
        self.assert_status(self.send('GET', '/auth/me'), 200)

    def test_every_library_route_and_auth_account_route_requires_a_session(self):
        for method, path in LIBRARY + [('GET', '/auth/me'), ('POST', '/auth/logout'), ('PUT', '/auth/password')]:
            with self.subTest(method=method, path=path):
                r = self.send(method, path)
                self.assert_status(r, 401, 'authentication_required')
                self.assertNotIn('Location', r.headers)

    def test_every_unsafe_route_requires_csrf_and_origin(self):
        self.signed_in()
        unsafe = [(method, path) for method, path in LIBRARY if method != 'GET']
        unsafe += [('POST', '/auth/logout'), ('PUT', '/auth/password'),
                   ('POST', '/auth/register'), ('POST', '/auth/login')]
        for method, path in unsafe:
            with self.subTest(method=method, path=path):
                self.assert_status(self.send(method, path, token=None), 403, 'csrf_failed')
                self.assert_status(self.send(method, path, origin='https://evil.test'), 403)
                self.assert_status(self.send(method, path, origin=None), 403)

    def test_preauth_registration_and_login_require_both_checks(self):
        self.bootstrap()
        for path in ['/auth/register', '/auth/login']:
            self.assert_status(self.send('POST', path, {'username': 'alice', 'password': PASSWORD}, token=None), 403)
            self.assert_status(self.send('POST', path, {'username': 'alice', 'password': PASSWORD}, origin='null'), 403)

    def test_bootstrap_origin_and_browser_fallback(self):
        self.assert_status(self.send('GET', '/auth/csrf', origin=None), 403)
        self.assert_status(self.send('GET', '/auth/csrf', origin='null'), 403)
        self.assert_status(self.send('GET', '/auth/csrf', origin='https://evil.test'), 403)
        r = self.send('GET', '/auth/csrf', origin=None,
                      headers={'Referer': ORIGIN + '/signin', 'Sec-Fetch-Site': 'same-origin'})
        self.assert_status(r, 200)
        self.assert_status(self.send('GET', '/auth/csrf', origin=None,
                                    headers={'Referer': ORIGIN + '.evil.test/signin', 'Sec-Fetch-Site': 'same-origin'}), 403)

    def test_csrf_expiry_refresh_and_context_binding(self):
        self.signed_in()
        old = self.tokens[self.client]
        self.bootstrap()
        self.assert_status(self.send('POST', '/programs', {'name': 'x', 'source': '1'}, token=old), 403)
        self.program()
        self.clock.now += 900
        self.assert_status(self.send('POST', '/programs', {'name': 'x', 'source': '1'}), 403)
        self.bootstrap()
        self.program('Fresh')
        second = self.app.test_client()
        self.bootstrap(second)
        self.assert_status(self.send('POST', '/auth/register', {'username': 'bravo', 'password': PASSWORD}, client=second, token=self.tokens[self.client]), 403)

    def test_anonymous_context_expiry_and_invalid_token_formats(self):
        self.bootstrap()
        for token in ['short', 'Bearer ' + self.tokens[self.client], self.tokens[self.client] + ',x', ' ' + self.tokens[self.client]]:
            self.assert_status(self.send('POST', '/auth/register', {'username': 'alice', 'password': PASSWORD}, token=token), 403)
        self.clock.now += 900
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 403)

    def test_two_accounts_cannot_read_modify_delete_or_infer_each_others_records(self):
        self.signed_in()
        program = self.program()
        collection = self.collection()
        case_body = {'name': 'Value', 'source': '40 + 2', 'expected': {'kind': 'value', 'value': '42'}}
        r = self.send('POST', f'/collections/{collection["id"]}/cases', case_body, headers={'If-Match': '"1"'})
        self.assert_status(r, 201)
        case_id = r.json['collection']['cases'][0]['id']
        other = self.app.test_client()
        self.signed_in('bravo', client=other)
        for kind, record in [('programs', program), ('collections', collection)]:
            self.assertEqual(self.send('GET', '/' + kind, client=other).json['items'], [])
            for method in ['GET', 'PUT', 'DELETE']:
                kwargs = {'body': {'name': 'Attack', 'source': '1'} if kind == 'programs' else {'name': 'Attack'}} if method == 'PUT' else {}
                hidden = self.send(method, f'/{kind}/{record["id"]}', client=other, **kwargs)
                missing = self.send(method, f'/{kind}/unknown', client=other, **kwargs)
                self.assert_status(hidden, 404)
                self.assertEqual(hidden.json, missing.json)
                self.assertNotIn('ETag', hidden.headers)
        for method, suffix in [('POST', ''), ('PUT', '/' + case_id), ('DELETE', '/' + case_id)]:
            r = self.send(method, f'/collections/{collection["id"]}/cases{suffix}', client=other,
                          body=case_body if method != 'DELETE' else DEFAULT)
            self.assert_status(r, 404)
        # Uniqueness is per user, so the second account can reuse both names.
        self.program(client=other)
        self.collection(client=other)
        self.assertEqual(self.send('GET', f'/programs/{program["id"]}').json['program'], program)

    def test_owner_id_body_query_and_headers_cannot_select_identity(self):
        result = self.signed_in()
        victim_id = result.json['account']['id']
        other = self.app.test_client()
        self.signed_in('bravo', client=other)
        self.assert_status(self.send('POST', '/programs', {'name': 'x', 'source': '1', 'owner_id': victim_id}, client=other), 400)
        self.assert_status(self.send('GET', '/programs?owner_id=' + victim_id, client=other), 400)
        self.assertEqual(self.send('GET', '/programs', client=other, headers={'X-User-ID': victim_id}).json['items'], [])

    def test_cursor_snapshots_are_private_stable_and_survive_same_account_relogin(self):
        self.signed_in()
        first = self.program('First')
        second = self.program('Second')
        page = self.send('GET', '/programs?limit=1').json
        token = page['next_cursor']
        self.assertIsNotNone(token)
        other = self.app.test_client()
        self.signed_in('bravo', client=other)
        stolen = self.send('GET', '/programs?cursor=' + token, client=other)
        unknown = self.send('GET', '/programs?cursor=unknown', client=other)
        self.assertEqual(self.assert_status(stolen, 400), unknown.json)
        self.send('DELETE', '/programs/' + second['id'], headers={'If-Match': '"1"'})
        expected = self.send('GET', '/programs?cursor=' + token).json
        self.assertEqual(expected['items'][0], second)
        self.assert_status(self.send('POST', '/auth/logout'), 204)
        self.login()
        self.assertEqual(self.send('GET', '/programs?cursor=' + token).json, expected)

    def test_revisions_case_order_and_atomic_failures_remain_correct(self):
        self.signed_in()
        record = self.program()
        path = '/programs/' + record['id']
        self.assert_status(self.send('PUT', path, {'name': 'Answer', 'source': '41 + 1'}), 428)
        r = self.send('PUT', path, {'name': 'Answer', 'source': '41 + 1'}, headers={'If-Match': '"1"'})
        self.assert_status(r, 200)
        self.assertEqual(r.headers['ETag'], '"2"')
        r = self.send('DELETE', path, headers={'If-Match': '"1"'})
        self.assert_status(r, 409, 'revision_conflict')
        collection = self.collection()
        path = '/collections/' + collection['id'] + '/cases'
        body = {'name': 'First', 'source': '40 + 2', 'expected': {'kind': 'value', 'value': '42'}}
        first = self.send('POST', path, body, headers={'If-Match': '"1"'}).json['collection']
        self.assert_status(self.send('POST', path, body, headers={'If-Match': '"2"'}), 409, 'duplicate_name')
        self.assertEqual(self.send('GET', '/collections/' + collection['id']).json['collection'], first)
        body['name'] = 'Second'
        second = self.send('POST', path, body, headers={'If-Match': '"2"'}).json['collection']
        case_id = first['cases'][0]['id']
        body['name'] = 'Edited'
        edited = self.send('PUT', path + '/' + case_id, body, headers={'If-Match': '"3"'}).json['collection']
        self.assertEqual([c['id'] for c in edited['cases']], [c['id'] for c in second['cases']])
        self.assertEqual(edited['revision'], 4)
        self.assertEqual(edited['cases'][0]['source'], '40 + 2')

    def test_capacity_and_snapshot_limits_are_per_account(self):
        self.signed_in()
        other = self.app.test_client()
        self.signed_in('bravo', client=other)
        with patch('MySolution.database_service.MAX_RECORDS', 1):
            self.program()
            self.assert_status(self.send('POST', '/programs', {'name': 'Another', 'source': '1'}), 409, 'capacity_limit')
            self.program(client=other)
        self.program('Second')
        self.program('Second', client=other)
        with patch('MySolution.database_service.MAX_SNAPSHOTS', 1):
            self.assert_status(self.send('GET', '/programs?limit=1'), 200)
            self.assert_status(self.send('GET', '/programs?limit=1'), 409)
            self.assert_status(self.send('GET', '/programs?limit=1', client=other), 200)

    def test_concurrent_same_revision_only_one_write_succeeds(self):
        self.signed_in()
        program = self.program()
        cookie = self.client.get_cookie('lambda_session').value
        token = self.tokens[self.client]
        def save(index):
            c = self.app.test_client()
            c.set_cookie('lambda_session', cookie)
            return self.send('PUT', '/programs/' + program['id'], {'name': 'Answer', 'source': str(index)},
                             client=c, token=token, headers={'If-Match': '"1"'}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(save, [1, 2])), [200, 409])

    def test_network_throttle_retry_after_and_fixed_window_recovery(self):
        self.register()
        for _ in range(20):
            self.assert_status(self.send('POST', '/auth/login', {'username': 'unknown', 'password': PASSWORD}), 401)
        r = self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD})
        self.assert_status(r, 429, 'rate_limited')
        self.assertEqual(r.headers['Retry-After'], '60')
        self.clock.now += 59
        self.assertEqual(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}).headers['Retry-After'], '1')
        self.clock.now += 1
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 200)

    def test_account_delay_is_bounded_and_does_not_lock_out_valid_password(self):
        self.register()
        for index in range(12):
            self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': NEW_PASSWORD}, peer=f'127.0.1.{index + 1}'), 401)
        self.assertTrue(self.delays)
        self.assertLessEqual(max(self.delays), 2)
        r = self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}, peer='127.0.2.1')
        self.assert_status(r, 200)
        self.assertNotIn(('login-account', 'alice'), self.auth.throttle.failures)
        self.assertTrue(all(seconds in {1, 2} for seconds in self.delays))

    def test_registration_account_limit_and_password_change_network_limit(self):
        self.bootstrap()
        for index in range(5):
            self.assert_status(self.send('POST', '/auth/register', {'username': 'alice', 'password': PASSWORD}, peer=f'127.2.0.{index + 1}'), 200)
        self.assert_status(self.send('POST', '/auth/register', {'username': 'alice', 'password': PASSWORD}, peer='127.2.0.9'), 429)
        self.login()
        for _ in range(10):
            self.assert_status(self.send('PUT', '/auth/password', {'current_password': 'wrong', 'new_password': NEW_PASSWORD}), 401)
        self.assert_status(self.send('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}), 429)
        self.clock.now += 60
        self.assert_status(self.send('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}), 200)

    def test_registration_network_limit_applies_across_different_names(self):
        self.bootstrap()
        for index in range(5):
            self.assert_status(self.send('POST', '/auth/register', {'username': 'user' + str(index), 'password': PASSWORD}), 200)
        self.assert_status(self.send('POST', '/auth/register', {'username': 'sixth', 'password': PASSWORD}), 429)

    def test_session_and_anonymous_context_capacity_are_bounded(self):
        self.auth.MAX_CONTEXTS = 1  # Test-only bound, not an authentication bypass.
        self.bootstrap()
        other = self.app.test_client()
        self.assert_status(self.send('GET', '/auth/csrf', client=other), 429)
        self.clock.now += 900
        self.bootstrap(other)
        self.auth.MAX_CONTEXTS = 10000
        self.signed_in()
        self.auth.MAX_SESSIONS = 1
        self.bootstrap(other)
        self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}, client=other), 429)
        self.assert_status(self.send('GET', '/auth/me'), 200)

    def test_library_storage_error_rolls_back_and_never_reports_success(self):
        self.signed_in()
        program = self.program()
        original_save = OwnerStore.save
        def interrupted_save(store, kind, record):
            original_save(store, kind, record)
            raise sqlite3.OperationalError('injected private failure after SQL write')
        with patch.object(OwnerStore, 'save', interrupted_save):
            with self.assertLogs(self.app.logger, 'ERROR'):
                self.assert_status(self.send('PUT', '/programs/' + program['id'],
                                            {'name': 'Changed', 'source': '1'}, headers={'If-Match': '"1"'}), 500)
        self.assertEqual(self.send('GET', '/programs/' + program['id']).json['program'], program)

    def test_concurrent_password_changes_cannot_keep_an_old_session(self):
        self.signed_in()
        cookie = self.client.get_cookie('lambda_session').value
        token = self.tokens[self.client]
        def change(index):
            client = self.app.test_client()
            client.set_cookie('lambda_session', cookie)
            return self.send('PUT', '/auth/password',
                             {'current_password': PASSWORD, 'new_password': NEW_PASSWORD + str(index)},
                             client=client, token=token).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(change, [1, 2])), [200, 401])
        self.assert_status(self.send('GET', '/auth/me'), 401)

    def test_restart_keeps_account_and_records_but_rejects_old_session_and_cursor(self):
        self.signed_in()
        program = self.program()
        self.program('Second')
        cursor = self.send('GET', '/programs?limit=1').json['next_cursor']
        cookie = self.client.get_cookie('lambda_session').value
        self.app.extensions['sqlite_database'].close()
        self.app = create_app(self.path, clock=self.clock, sleeper=self.delays.append)
        self.addCleanup(self.app.extensions['sqlite_database'].close)
        self.app.test_client_class = LocalClient
        self.client = self.app.test_client()
        self.client.set_cookie('lambda_session', cookie)
        self.assert_status(self.send('GET', '/auth/me'), 401)
        self.login()
        self.assertEqual(self.send('GET', '/programs/' + program['id']).json['program'], program)
        self.assert_status(self.send('GET', '/programs?cursor=' + cursor), 400)

    def test_credentials_never_appear_in_public_responses_or_error_logs(self):
        login = self.signed_in()
        cookie = self.client.get_cookie('lambda_session').value
        token = login.json['csrf_token']
        encoded = self.app.extensions['sqlite_database'].account_by_name('alice')['password_hash']
        for response in [self.send('GET', '/auth/me'), self.send('GET', '/programs'), self.send('GET', '/health')]:
            for secret in [PASSWORD, cookie, token, encoded]:
                self.assertNotIn(secret, response.get_data(as_text=True))
        error = RuntimeError('private details: ' + '|'.join([PASSWORD, cookie, token, encoded, str(self.path)]))
        with patch.object(self.auth.accounts, 'account_by_id', side_effect=error):
            with self.assertLogs(self.app.logger, 'ERROR') as captured:
                response = self.send('GET', '/auth/me')
        self.assert_status(response, 500, 'internal_error')
        for secret in [PASSWORD, cookie, token, encoded, str(self.path)]:
            self.assertNotIn(secret, response.get_data(as_text=True))
            self.assertNotIn(secret, '\n'.join(captured.output))

    def test_storage_failures_fail_closed_and_password_update_failure_revokes_sessions(self):
        self.signed_in()
        with patch.object(self.auth.accounts, 'change_password', side_effect=sqlite3.OperationalError('private database error')):
            with self.assertLogs(self.app.logger, 'ERROR'):
                self.assert_status(self.send('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}), 500)
        self.assert_status(self.send('GET', '/auth/me'), 401)
        self.login()
        with patch.object(self.auth.accounts, 'account_by_name', side_effect=sqlite3.OperationalError('private database error')):
            self.bootstrap()
            with self.assertLogs(self.app.logger, 'ERROR'):
                self.assert_status(self.send('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD}), 500)

    def test_safe_reads_do_not_change_library_and_protocol_errors_stay_json(self):
        self.signed_in()
        program = self.program()
        for _ in range(2):
            self.assertEqual(self.send('GET', '/programs/' + program['id']).json['program'], program)
        self.assert_status(self.send('POST', '/programs', data=b'{"name":"x","name":"y"}', content_type='application/json'), 400)
        self.assert_status(self.send('POST', '/programs', data=b'{}', content_type='text/plain'), 415)
        self.assert_status(self.send('POST', '/programs', data=b'x' * 262145, content_type='application/json'), 413)
        self.assert_status(self.send('GET', '/programs?unknown=value'), 400)
        self.assert_status(self.send('OPTIONS', '/programs'), 405)
        self.assert_status(self.send('GET', '/programs/'), 404)

    def test_host_and_forwarded_headers_cannot_change_cookie_policy(self):
        c = self.app.test_client()
        r = c.get('/api/v1/auth/csrf', base_url='http://evil.test:8001', headers={'Origin': ORIGIN})
        self.assertEqual(r.status_code, 400)
        self.assert_status(self.send('GET', '/auth/csrf', peer='203.0.113.1'), 400)
        r = self.send('GET', '/auth/csrf', headers={'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'evil.test'})
        self.assert_status(r, 200)
        self.assertNotIn('Secure', r.headers['Set-Cookie'])


if __name__ == '__main__':
    unittest.main()
