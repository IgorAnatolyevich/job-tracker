"""Importing a search already under way."""

from datetime import datetime
from typing import Any

from ...services.imports import ImportService
from ..schema import ImportItemArg
from .base import ToolSet, dump


class ImportTools(ToolSet):
    """Tools for importing a search under way."""

    def __init__(self, imports: ImportService) -> None:
        self._imports = imports

    def add_applications(self, items: list[ImportItemArg]) -> dict[str, Any]:
        """Add many applications at once, for example when importing a pasted list.

        Each item accepts the same fields as add_application; at most {max_import_items}
        items per call.
        One bad item or duplicate does not stop the others: the result lists what was created
        and what was skipped, with the reason (duplicate_of names the application already
        tracked; resend such an item with allow_duplicate to add it anyway). If anything
        unexpected fails, nothing from the batch is stored.
        """
        return dump(self._imports.add_many(items))

    def set_reply_date(self, application_id: int, replied_at: datetime) -> dict[str, Any]:
        """Record when the company replied, for an application added already answered.

        Use it for applications added straight into screening, interview, offer or rejected
        (for example from an imported list), so that reply timing appears in
        response_analytics. replied_at is an ISO 8601 moment with a timezone, such as the
        Date of the company's email. Applications whose replies were recorded with
        update_status are refused: their history already has the dates.
        """
        history = self._imports.set_reply_date(application_id, replied_at)
        return {"application_id": application_id, "history": [dump(h) for h in history]}
