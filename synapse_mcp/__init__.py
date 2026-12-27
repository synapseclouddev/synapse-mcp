"""Run work on a Synapse cluster: a Python library and an MCP server."""

from importlib.metadata import version

from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import ConfigError, ServerError, SynapseError
from synapse_mcp.models import Placement, Stage
from synapse_mcp.types import (
    ClusterDetails,
    Job,
    JobPage,
    JobSummary,
    LogChunk,
    MachineGuide,
    Node,
    SentProject,
    StageState,
    Task,
    TaskDetail,
    Workflow,
    WorkflowSummary,
)

__version__ = version("synapsecloud-mcp")

__all__ = [
    "Cluster",
    "ClusterDetails",
    "ConfigError",
    "Job",
    "JobPage",
    "JobSummary",
    "LogChunk",
    "MachineGuide",
    "Node",
    "Placement",
    "SentProject",
    "ServerError",
    "Stage",
    "StageState",
    "SynapseError",
    "Task",
    "TaskDetail",
    "Workflow",
    "WorkflowSummary",
]
