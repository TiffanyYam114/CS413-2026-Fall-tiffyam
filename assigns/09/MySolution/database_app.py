"""REST transport. From assigns/09: python -B -m MySolution.database_app"""

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

from .database_errors import ApiError, invalid
from .database_service import DatabaseService
from .database_validation import MAX_BODY_BYTES, list_parameters, parse_json, validate_token

PREFIX = "/api/v1"


def create_app(store=None):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES
    app.url_map.merge_slashes = False
    service = DatabaseService(store)
    app.extensions["database_service"] = service

    @app.before_request
    def check_request():
        raw = request.get_data()
        if request.url_rule is None:
            return None  # The routing error handler supplies JSON for 404/405.
        if request.method == "HEAD":
            adapter = app.url_map.bind_to_environ(request.environ)
            allowed = sorted(set(adapter.allowed_methods(request.path)) - {"HEAD", "OPTIONS"})
            raise ApiError(405, "method_not_allowed", "Method not allowed.",
                           headers={"Allow": ", ".join(allowed)})
        for field, value in (request.view_args or {}).items():
            if field in {"record_id", "collection_id", "case_id"}:
                validate_token(value, field)
        is_list = request.endpoint in {"programs_list", "collections_list"}
        if request.args and not is_list:
            raise invalid("This route accepts no query parameters.")
        if request.method in {"GET", "DELETE"} and raw:
            raise invalid("GET and DELETE requests must have no body.")

    @app.after_request
    def response_headers(response):
        response.headers["Cache-Control"] = "no-store"
        if response.status_code == 204:
            response.headers.pop("Content-Type", None)
        return response

    @app.errorhandler(ApiError)
    def api_error(error):
        response = jsonify(error.body())
        response.status_code = error.status
        response.headers.update(error.headers)
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        errors = {
            400: ("invalid_request", "Invalid HTTP request."),
            404: ("record_not_found", "Record or route not found."),
            405: ("method_not_allowed", "Method not allowed."),
            413: ("request_too_large", f"HTTP body must contain at most {MAX_BODY_BYTES} bytes."),
            415: ("unsupported_media_type", "Use Content-Type: application/json with UTF-8 text."),
        }
        code, message = errors.get(error.code, ("internal_error", "An unexpected server error occurred."))
        headers = {}
        if error.code == 405:
            headers["Allow"] = ", ".join(sorted(set(error.valid_methods or ()) - {"HEAD", "OPTIONS"}))
        return api_error(ApiError(error.code if error.code in errors else 500,
                                  code, message, headers=headers))

    @app.errorhandler(Exception)
    def unexpected_error(error):
        app.logger.exception("Unexpected database service failure")
        return api_error(ApiError(500, "internal_error", "An unexpected server error occurred."))

    def body():
        charset = request.mimetype_params.get("charset", "utf-8").lower()
        if request.mimetype != "application/json" or charset != "utf-8":
            raise ApiError(415, "unsupported_media_type", "Use Content-Type: application/json with UTF-8 text.")
        return parse_json(request.get_data())

    def record_response(kind, record, status=200, location=False):
        key = "program" if kind == "programs" else "collection"
        response = jsonify({key: record})
        response.status_code = status
        response.headers["ETag"] = f'"{record["revision"]}"'
        if location:
            response.headers["Location"] = f'{PREFIX}/{kind}/{record["id"]}'
        return response

    def health():
        return jsonify({"status": "ok", "version": "1.0"})

    app.add_url_rule(f"{PREFIX}/health", "health", health, methods=["GET"], provide_automatic_options=False)

    def register_records(kind):
        def create_record():
            return record_response(kind, service.create(kind, body()), 201, location=True)

        def list_records():
            limit, cursor = list_parameters(request.args)
            return jsonify(service.list(kind, limit, cursor))

        def get_record(record_id):
            return record_response(kind, service.get(kind, record_id))

        def update_record(record_id):
            record = service.update(kind, record_id, body(), request.headers.get("If-Match"))
            return record_response(kind, record)

        def delete_record(record_id):
            service.delete(kind, record_id, request.headers.get("If-Match"))
            return Response(status=204)

        for method, suffix, action, handler in (
            ("POST", "", "create", create_record),
            ("GET", "", "list", list_records),
            ("GET", "/<record_id>", "get", get_record),
            ("PUT", "/<record_id>", "update", update_record),
            ("DELETE", "/<record_id>", "delete", delete_record),
        ):
            app.add_url_rule(f"{PREFIX}/{kind}{suffix}", f"{kind}_{action}", handler,
                             methods=[method], provide_automatic_options=False)

    register_records("programs")
    register_records("collections")

    def add_case(collection_id):
        record = service.mutate_case(collection_id, "add", request.headers.get("If-Match"), body())
        return record_response("collections", record, 201)

    def update_case(collection_id, case_id):
        record = service.mutate_case(collection_id, "update", request.headers.get("If-Match"), body(), case_id)
        return record_response("collections", record)

    def delete_case(collection_id, case_id):
        record = service.mutate_case(collection_id, "delete", request.headers.get("If-Match"), case_id=case_id)
        return record_response("collections", record)

    for method, suffix, endpoint, handler in (
        ("POST", "", "add_case", add_case),
        ("PUT", "/<case_id>", "update_case", update_case),
        ("DELETE", "/<case_id>", "delete_case", delete_case),
    ):
        app.add_url_rule(f"{PREFIX}/collections/<collection_id>/cases{suffix}", endpoint, handler,
                         methods=[method], provide_automatic_options=False)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8001, debug=False, threaded=True)
