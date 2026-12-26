from app.enums import SubStatus


class StageFailed(Exception):
    """A stage ended the request on purpose, after recording the details on its files."""

    def __init__(self, sub_status: SubStatus) -> None:
        super().__init__(sub_status.value)
        self.sub_status = sub_status
