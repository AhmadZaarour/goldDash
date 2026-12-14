"""Stock buckets are selectable only in a combined deployment."""

from typing import Annotated, Literal

from pydantic import AfterValidator

from app.core.workspace import workspace_mode


def enabled_placement(value: str) -> str:
    if workspace_mode() not in {"both", value}:
        raise ValueError("Stock placement is disabled")
    return value


def default_placement() -> str:
    # Preserve the original API default for combined deployments.
    return "showroom" if workspace_mode() == "showroom" else "factory"


Placement = Annotated[Literal["factory", "showroom"], AfterValidator(enabled_placement)]
