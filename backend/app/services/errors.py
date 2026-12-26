from app.schemas import FieldError


class InputRejected(Exception):
    """The caller sent something invalid. Becomes a 422 with per-field messages."""

    def __init__(self, errors: list[FieldError]) -> None:
        super().__init__("input rejected")
        self.errors = errors

    @classmethod
    def single(cls, field: str, message: str) -> "InputRejected":
        return cls([FieldError(field=field, message=message)])
