"""The shape of what the server answers."""

from typing import Any, NotRequired, TypedDict


class Node(TypedDict):
    agent_id: str
    name: str
    os: str
    arch: str
    cpus: int
    memory_mb: int
    state: str
    running: int
    completed: int
    last_seen_secs: int
    shell: bool
    labels: list[str]
    drained: bool
    key: str
    taints: NotRequired[list[str]]
    on_battery: NotRequired[bool]
    containers_only: NotRequired[bool]
    usage: NotRequired[dict[str, Any]]
    history: NotRequired[list[dict[str, Any]]]
    reputation: NotRequired[list[dict[str, Any]]]
    tools: NotRequired[list[dict[str, str]]]
    remote_install: NotRequired[bool]
    installable: NotRequired[list[str]]
    installs: NotRequired[list[dict[str, Any]]]


class ClusterDetails(TypedDict):
    url: str
    id: str
    email: NotRequired[str | None]
    nodes: int
    max_nodes: int
    storage_bytes: int
    max_storage_bytes: int
    max_upload_bytes: int
    retention_secs: int
    application: NotRequired[dict[str, Any]]


class MachineGuide(TypedDict):
    server: str
    reachable_by_other_machines: bool
    install: str
    agent: str
    browser: str
    join_token_included: bool


class SentProject(TypedDict):
    project: str
    files: int
    bytes: int
    files_sent: int
    bytes_sent: int
    left_out: dict[str, str]
    left_out_total: int


class Task(TypedDict):
    task_id: int
    status: str
    attempts: int
    agent: str | None
    elapsed_ms: int | None
    outcome: str | None
    outputs: list[str]
    log: bool
    quarantined: bool


class TaskDetail(Task):
    events: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    held: NotRequired[str | None]


class LogChunk(TypedDict):
    start: int
    end: int
    first: int
    total: NotRequired[int]
    text: str


class TestFailure(TypedDict):
    name: str
    message: str


class Report(TypedDict):
    """The tests of one part of a suite."""

    tests: int
    passed: int
    failed: int
    skipped: int
    seconds: float
    failures: list[TestFailure]


class Notes(TypedDict):
    """What the server adds to the answer of a request that sends work."""

    repeated: NotRequired[bool]
    storage_left_bytes: NotRequired[int]


class Freed(TypedDict):
    freed_bytes: int


class Job(TypedDict):
    job_id: str
    total: int
    staging: int
    pending: int
    running: int
    done: int
    failed: int
    tasks: list[Task]
    finished: bool
    log: NotRequired[LogChunk]
    module_sha: NotRequired[str]
    sent: NotRequired[SentProject]
    repeated: NotRequired[bool]
    storage_left_bytes: NotRequired[int]
    results: NotRequired[dict[str, Any]]


class JobSummary(TypedDict):
    id: str
    status: str
    total: int
    completed: int
    running: int
    failed: int
    queued: int
    created_ms: int
    started_ms: int | None
    finished_ms: int | None
    application: NotRequired[str]


class JobPage(TypedDict):
    items: list[JobSummary]
    next_cursor: str | None
    total: int
    newer: int
    now: int


class StageState(TypedDict):
    name: str
    state: str
    needs: list[str]
    shards: int
    reason: NotRequired[str | None]
    job_id: NotRequired[str | None]


class Workflow(TypedDict):
    id: str
    status: str
    created_ms: int
    finished_ms: int | None
    now: int
    stages: list[StageState]
    finished: bool
    sent: NotRequired[SentProject]
    repeated: NotRequired[bool]
    storage_left_bytes: NotRequired[int]


class Note(TypedDict):
    level: str
    message: str


class Parameter(TypedDict):
    name: str
    description: str
    type: str
    options: list[str]
    value: str
    required: bool


class Problem(TypedDict):
    message: str
    line: NotRequired[int | None]
    column: NotRequired[int | None]


class Translation(TypedDict):
    """A pipeline of another system, or of Synapse, as the stages of a workflow."""

    format: str
    stages: list[dict[str, Any]]
    notes: list[Note]
    parameters: list[Parameter]
    sources: list[str]
    checkout: bool
    problem: Problem | None


class WorkflowSummary(TypedDict):
    id: str
    status: str
    created_ms: int
    finished_ms: int | None
    stages: int
    settled: int
    application: NotRequired[str]
