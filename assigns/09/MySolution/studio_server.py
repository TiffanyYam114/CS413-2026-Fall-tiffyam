"""Serve the browser studio and forward requests to the two local services.

This server has no database or interpreter. It only forwards HTTP requests
to fixed local addresses, so the browser does not need cross-origin access.
"""

from pathlib import Path
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

WEB = Path(__file__).with_name("web")


def create_app(database_url="http://127.0.0.1:8001", execution_url="http://127.0.0.1:8000"):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 262_144

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/web/<path:filename>")
    def assets(filename):
        return send_from_directory(WEB, filename)

    def failure(status, code, message):
        return jsonify({"error": {"code": code, "message": message}}), status

    def forward(base, path, label):
        query = request.query_string.decode("ascii")
        target = base.rstrip("/") + path + ("?" + query if query else "")
        headers = {key: request.headers[key] for key in ("Content-Type", "If-Match") if key in request.headers}
        raw = request.get_data()
        upstream_request = Request(target, data=raw if raw else None, headers=headers, method=request.method)
        try:
            try:
                upstream = urlopen(upstream_request, timeout=8)
            except HTTPError as error:
                upstream = error  # Preserve API errors, their bodies, and ETags.
            with upstream:
                response = Response(upstream.read(), status=upstream.code)
                response.headers.pop("Content-Type", None)
                for key in ("Content-Type", "ETag", "Location", "Allow"):
                    if key in upstream.headers:
                        response.headers[key] = upstream.headers[key]
                return response
        except (TimeoutError, socket.timeout):
            return failure(504, "transport_timeout", f"{label} did not respond in time. Reload before retrying a save.")
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                return failure(504, "transport_timeout", f"{label} did not respond in time. Reload before retrying a save.")
            return failure(502, "service_unavailable", f"Cannot reach {label}. Check that its server is running.")
        except (OSError, ValueError):
            return failure(502, "service_unavailable", f"Cannot reach {label}. Check that its server is running.")

    @app.route("/api/v1/<path:resource>", methods=["GET", "POST", "PUT", "DELETE"], provide_automatic_options=False)
    def database(resource):
        # Use the original encoded path so IDs cannot change URL structure.
        path = request.environ.get("RAW_URI", request.full_path).split("?", 1)[0]
        return forward(database_url, path, "the database service on port 8001")

    @app.post("/rpc")
    def execute():
        return forward(execution_url, "/rpc", "the LAMBDA3 service on port 8000")

    @app.errorhandler(HTTPException)
    def http_error(error):
        return failure(error.code, "http_error", error.name)

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8002, debug=False, threaded=True)
