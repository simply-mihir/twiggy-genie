"""One error type for every business-rule failure; each transport renders it its own way."""


class TwiggyError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, **self.details}}
