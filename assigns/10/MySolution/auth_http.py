"""HTTP adapter for authentication. Business rules stay in AuthService."""

from urllib.parse import urlsplit

from flask import g, jsonify, request, Response

from .auth_policy import is_loopback
from .auth_service import authentication_required, csrf_failed
from .database_errors import ApiError, invalid


class AuthHTTP:
    PUBLIC = {'health', 'auth_csrf', 'auth_register', 'auth_login', 'studio', 'studio_asset', 'rpc'}

    def __init__(self, app, auth, read_body):
        self.auth = auth
        self.settings = auth.settings
        self.body = read_body
        for method, name, handler in (
            ('GET', 'csrf', self.bootstrap),
            ('POST', 'register', self.register),
            ('POST', 'login', self.login),
            ('POST', 'logout', self.logout),
            ('GET', 'me', self.me),
            ('PUT', 'password', self.change_password),
        ):
            app.add_url_rule('/api/v1/auth/' + name, 'auth_' + name, handler,
                             methods=[method], provide_automatic_options=False)

    def cookie(self, name, *, context=False):
        values = request.cookies.getlist(name)
        if len(values) > 1:
            raise csrf_failed() if context else authentication_required()
        return values[0] if values else None

    def origin(self, *, bootstrap=False):
        supplied = request.headers.get('Origin')
        if supplied == self.settings.origin:
            return
        if bootstrap and supplied is None and request.headers.get('Sec-Fetch-Site') == 'same-origin':
            try:
                referer = urlsplit(request.headers.get('Referer', ''))
                if (referer.username is None and referer.password is None
                        and f'{referer.scheme}://{referer.netloc}' == self.settings.origin):
                    return
            except ValueError:
                pass
        raise csrf_failed()

    def guard(self):
        # The configured origin, not caller-supplied forwarded headers, selects
        # the cookie policy. HTTPS deployments must reach this app as HTTPS.
        origin = urlsplit(self.settings.origin)
        if request.host.lower() != origin.netloc or request.scheme != origin.scheme:
            raise ApiError(400, 'invalid_request', 'Request must use the configured application origin.')
        if not self.settings.secure and not is_loopback(request.remote_addr or ''):
            raise ApiError(400, 'invalid_request', 'Local HTTP accepts only loopback clients.')
        if request.endpoint == 'rpc':
            return  # Public execution never resolves accounts or library data.
        protected = request.endpoint not in self.PUBLIC
        g.session = self.auth.authenticate(self.cookie(self.settings.session_cookie), required=protected)
        if request.endpoint != 'rpc' and request.method in {'POST', 'PUT', 'DELETE', 'PATCH'}:
            self.origin()
            self.auth.check_csrf(g.session, self.cookie(self.settings.context_cookie, context=True),
                                 request.headers.get('X-CSRF-Token'))

    def set_cookie(self, response, name, value, seconds):
        response.set_cookie(name, value, max_age=seconds, secure=self.settings.secure,
                            httponly=True, samesite='Lax', path='/')

    def clear_cookie(self, response, name):
        self.set_cookie(response, name, '', 0)

    def bootstrap(self):
        if request.get_data():
            raise invalid('GET requests must have no body.')
        self.origin(bootstrap=True)
        token, raw_context = self.auth.bootstrap(g.session, self.cookie(self.settings.context_cookie, context=True))
        response = jsonify({'csrf_token': token, 'expires_in': self.settings.csrf_seconds})
        if raw_context is not None:
            self.set_cookie(response, self.settings.context_cookie, raw_context, self.settings.csrf_seconds)
        return response

    def register(self):
        return jsonify(self.auth.register(self.body(), request.remote_addr or '<unknown>'))

    def grant_response(self, grant):
        response = jsonify({'account': grant.account, 'csrf_token': grant.csrf_token,
                            'expires_in': self.settings.csrf_seconds})
        self.set_cookie(response, self.settings.session_cookie, grant.cookie, self.settings.absolute_seconds)
        self.clear_cookie(response, self.settings.context_cookie)
        return response

    def login(self):
        grant = self.auth.login(self.body(), request.remote_addr or '<unknown>', g.session,
                                self.cookie(self.settings.context_cookie, context=True))
        return self.grant_response(grant)

    def logout(self):
        if request.get_data():
            raise invalid('Logout must have no body.')
        self.auth.logout(g.session, self.cookie(self.settings.context_cookie, context=True))
        response = Response(status=204)
        self.clear_cookie(response, self.settings.session_cookie)
        self.clear_cookie(response, self.settings.context_cookie)
        return response

    def me(self):
        return jsonify({'account': self.auth.me(g.session)})

    def change_password(self):
        grant = self.auth.change_password(g.session, self.body(), request.remote_addr or '<unknown>')
        return self.grant_response(grant)
