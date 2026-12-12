"""Same-origin public studio assets and isolated Assign07 execution route."""
from pathlib import Path
from flask import send_from_directory
from .Assig07.rpc_app import create_app as execution_app

WEB = Path(__file__).with_name('web')
ASSETS = {path.name for path in WEB.iterdir() if path.suffix in {'.mjs', '.css'}}


def register_studio(app):
    def index():
        return send_from_directory(WEB, 'index.html')

    for route in ('/', '/signin', '/register'):
        app.add_url_rule(route, 'studio', index, methods=['GET'], provide_automatic_options=False)

    def asset(filename):
        from flask import abort
        if filename not in ASSETS:
            abort(404)
        return send_from_directory(WEB, filename)

    app.add_url_rule('/studio/<path:filename>', 'studio_asset', asset,
                     methods=['GET'], provide_automatic_options=False)
    # Reuse the real JSON-RPC transport and dispatcher. It has no reference to
    # authentication, library services, or the database.
    rpc = execution_app()
    app.extensions['rpc_dispatcher'] = rpc.extensions['rpc_dispatcher']
    app.add_url_rule('/rpc', 'rpc', rpc.view_functions['rpc'],
                     methods=['POST'], provide_automatic_options=False)
