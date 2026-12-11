"""Errors shared by the database layers, without any Flask dependency."""


class ApiError(Exception):
    def __init__(self, status, code, message, *, current_revision=None, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.current_revision = current_revision
        self.headers = headers or {}

    def body(self):
        error = {"code": self.code, "message": self.message}
        if self.current_revision is not None:
            error["current_revision"] = self.current_revision
        return {"error": error}


def invalid(message):
    return ApiError(400, "invalid_request", message)


def missing():
    return ApiError(404, "record_not_found", "Record or route not found.")


def capacity(message):
    return ApiError(409, "capacity_limit", message)
