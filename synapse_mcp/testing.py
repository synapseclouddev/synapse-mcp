"""Splits a test suite over machines and joins the reports of the parts."""

import json
from collections.abc import Sequence
from typing import Any, Literal, NamedTuple
from xml.etree import ElementTree

from synapse_mcp.errors import SynapseError
from synapse_mcp.types import Report, TestFailure

Runner = Literal["pytest", "nextest", "jest", "vitest", "custom"]

JUNIT = "synapse-report.xml"
JEST = "synapse-report.json"
REPORTS = (JUNIT, JEST)
MAX_MESSAGE = 1500

COMMANDS: dict[Runner, str] = {
    "pytest": "python -m pytest",
    "nextest": "cargo nextest run",
    "jest": "npx jest",
    "vitest": "npx vitest run",
}

PART = '"$SYNAPSE_SHARD/$SYNAPSE_SHARDS"'
IGNORED = ("node_modules", ".venv", "venv", ".tox", ".git", "build", "dist")
NO_TESTS = 5

PYTEST = r"""files=$(find {paths} \( {ignored} \) -prune -o -type f \( -name 'test_*.py' -o -name '*_test.py' \) -print |
  LC_ALL=C sort | awk -v n="$SYNAPSE_SHARDS" -v i="$SYNAPSE_SHARD" 'NR % n == i % n')
if [ -z "$files" ]; then
  echo "no test files for part $SYNAPSE_SHARD of $SYNAPSE_SHARDS"
  exit 0
fi
IFS='
'
set -f
code=0
{command} --junitxml={report} $files || code=$?
[ "$code" = {no_tests} ] || exit "$code"
"""

NEXTEST = r"""printf '[profile.default.junit]\npath = "%s/{report}"\n' "$PWD" > synapse-nextest.toml
{command} --tool-config-file "synapse:$PWD/synapse-nextest.toml" --partition "hash:$SYNAPSE_SHARD/$SYNAPSE_SHARDS"
"""


class Suite(NamedTuple):
    """The command of each part and the files it brings back."""

    command: str
    artifacts: list[str]


def suite(runner: Runner, command: str | None, setup: str | None, paths: Sequence[str]) -> Suite:
    if runner == "custom" and not command:
        raise SynapseError("a custom runner needs a command that reads SYNAPSE_SHARD and SYNAPSE_SHARDS")

    if paths and runner != "pytest":
        raise SynapseError("paths are for pytest: put them in the command of another runner")

    command = command or COMMANDS[runner]
    report = JEST if runner == "jest" else JUNIT

    match runner:
        case "pytest":
            line = PYTEST.format(
                paths=" ".join(quote(path) for path in paths or ["."]),
                ignored=" -o ".join(f"-name {name}" for name in IGNORED),
                command=command,
                report=report,
                no_tests=NO_TESTS,
            )

        case "nextest":
            line = NEXTEST.format(command=command, report=report)

        case "jest":
            line = f"{command} --shard={PART} --passWithNoTests --json --outputFile={report}"

        case "vitest":
            reporters = f"--reporter=default --reporter=junit --outputFile.junit={report}"
            line = f"{command} --shard={PART} --passWithNoTests {reporters}"

        case "custom":
            line = command

    return Suite("\n".join(["set -e", *([setup] if setup else []), line]), [report])


def quote(path: str) -> str:
    if path.startswith("-") or "\0" in path:
        raise SynapseError(f"bad path {path!r}")

    escaped = path.replace("'", "'\\''")

    return f"'{escaped}'"


def read_report(name: str, content: bytes) -> Report:
    try:
        return _jest(content) if name == JEST else _junit(content)

    except (ValueError, KeyError, TypeError, AttributeError, ElementTree.ParseError):
        raise SynapseError(f"{name} is not a test report") from None


def _junit(content: bytes) -> Report:
    if b"<!" in content[: content.find(b"<testsuite")]:
        raise ValueError("a report has no document type")

    failures: list[TestFailure] = []
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    seconds = 0.0

    for case in ElementTree.fromstring(content).iter("testcase"):  # noqa: S314
        seconds += float(case.get("time") or 0)
        problem = next(
            (found for kind in ("failure", "error") if (found := case.find(kind)) is not None), None
        )

        if problem is None:
            counts["passed" if case.find("skipped") is None else "skipped"] += 1

            continue

        counts["failed"] += 1
        name = "::".join(part for part in (case.get("classname"), case.get("name")) if part)
        failures.append(_failure(name, problem.text or problem.get("message") or ""))

    return _report(counts, seconds, failures)


def _jest(content: bytes) -> Report:
    failures: list[TestFailure] = []
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    seconds = 0.0

    for file in json.loads(content)["testResults"]:
        cases = file["assertionResults"]
        seconds += max(file.get("endTime", 0) - file.get("startTime", 0), 0) / 1000

        if file["status"] == "failed" and not cases:
            counts["failed"] += 1
            failures.append(_failure(str(file["name"]), str(file.get("message") or "")))

        for case in cases:
            kind = case["status"] if case["status"] in ("passed", "failed") else "skipped"
            counts[kind] += 1

            if kind == "failed":
                failures.append(_failure(case["fullName"], "\n".join(case.get("failureMessages") or [])))

    return _report(counts, seconds, failures)


def _failure(name: str, message: str) -> TestFailure:
    text = message.strip()

    return {"name": name, "message": text if len(text) <= MAX_MESSAGE else f"[...]{text[-MAX_MESSAGE:]}"}


def _report(counts: dict[str, int], seconds: float, failures: list[TestFailure]) -> Report:
    return {
        "tests": sum(counts.values()),
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "seconds": round(seconds, 2),
        "failures": failures,
    }


def merge(parts: Sequence[tuple[int, Report]], shown: int) -> dict[str, Any]:
    """The sum of the reports. Each failure names the task where its log is."""
    total = {
        key: sum(report[key] for _, report in parts)  # type: ignore[literal-required]
        for key in ("tests", "passed", "failed", "skipped")
    }
    failures = [
        {"task_id": task_id, **failure} for task_id, report in parts for failure in report["failures"]
    ]

    return {
        **total,
        "seconds": round(sum(report["seconds"] for _, report in parts), 2),
        "failures": failures[:shown],
        "failures_total": len(failures),
    }
