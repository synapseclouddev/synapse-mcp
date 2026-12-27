from typing import Annotated

from mcp_types import ToolAnnotations
from pydantic import Field

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
RUN = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
CANCEL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)
DRAIN = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
REVOKE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)
SAVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)

Wait = Annotated[int, Field(ge=0, le=45, description="Seconds to wait for the end before answering")]
Timeout = Annotated[int, Field(ge=1, description="The task is killed after this time")]
TaskId = Annotated[int, Field(ge=0)]
WaitForNode = Annotated[
    bool, Field(description="Queue the work even if no connected machine can run it. Otherwise it is refused")
]
