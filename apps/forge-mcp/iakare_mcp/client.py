"""The only way the tools reach the API: GET, and the validation of an inline document, which the API does not store."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from iakare_core.eval_cli import Api, ApiError

# Ids go into URL paths: anything else ("..", "/", "?") could reach another endpoint.
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def safe_id(value: str) -> str:
    if not SAFE_ID.match(value) or ".." in value:
        raise ApiError(f"{value[:60]!r} is not a valid id")
    return value


class ReadOnlyForge:
    def __init__(self, api: Api, *, project: str | None = None) -> None:
        self._api = api
        self.project = safe_id(project) if project else None

    def get(self, *path: str, **query: str | int | None) -> Any:
        url = "/api/v1/" + "/".join(safe_id(p) for p in path)
        given = {k: v for k, v in query.items() if v is not None}
        return self._api.call("GET", f"{url}?{urllib.parse.urlencode(given)}" if given else url)

    def ready(self) -> Any:
        return self._api.call("GET", "/health/ready")

    def validate(self, document: dict[str, Any]) -> dict[str, Any]:
        """No stack id is ever sent: with one, the API would record the validation."""
        report: dict[str, Any] = self._api.call("POST", "/api/v1/validations", {"document": document})["report"]
        return report

    def of_design(self, stack_id: str, *path: str, **query: str | int | None) -> Any:
        """A read below one design, refused when the design is outside the configured project."""
        if self.project and self.get("stacks", stack_id)["projectId"] != self.project:
            raise ApiError("this design belongs to another project; this server is limited to one (IAKARE_MCP_PROJECT)")
        return self.get("stacks", stack_id, *path, **query)

    def check_project(self, project_id: str) -> str:
        if self.project and project_id != self.project:
            raise ApiError("this server is limited to another project (IAKARE_MCP_PROJECT)")
        return project_id
