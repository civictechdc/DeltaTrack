"""Check merge, validation and release boundaries against the actual workflows."""

import ast
import re
import shlex
from collections import Counter
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
REQUIRED_CHECK_WORKFLOWS = {"ci.yml": "test", "security.yml": "pip-audit (production deps)"}


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(name):
    data = workflow(name)
    # PyYAML reads an unquoted on as True.
    return data.get("on", data.get(True))


@pytest.mark.parametrize(("filename", "context"), REQUIRED_CHECK_WORKFLOWS.items())
def test_required_checks_report_to_a_merge_queue(filename, context):
    events = triggers(filename)
    queue = events["merge_group"] or {}
    assert "checks_requested" in queue.get("types", ["checks_requested"])
    assert "pull_request" in events
    jobs = workflow(filename)["jobs"]
    key = "test" if filename == "ci.yml" else "pip-audit"
    assert jobs[key].get("name", key) == context
    assert not jobs[key].get("continue-on-error")
    assert {"main", "develop"} <= set(events["push"]["branches"])
    pr = events["pull_request"] or {}
    assert {"main", "develop"} <= set(pr.get("branches", ["main", "develop"]))
    assert not {"paths", "paths-ignore", "branches-ignore"} & pr.keys()
    standard = {"opened", "synchronize", "reopened"}
    assert standard <= set(pr.get("types", standard))
    if filename == "security.yml":
        assert "edited" in pr["types"]


def test_ci_runs_on_pushes_to_develop():
    # Every landed revision needs a verdict, even after a later push.
    ci = workflow("ci.yml")
    assert "develop" in triggers("ci.yml")["push"]["branches"]
    concurrency = ci.get("concurrency")
    if isinstance(concurrency, dict):
        assert not concurrency.get("cancel-in-progress", False)


@pytest.mark.parametrize("name", ["deploy.yml", "publish-offline.yml", "update-examples.yml"])
def test_production_deploys_only_from_main(name):
    events = triggers(name)
    assert set(events) == {"push"}
    assert events["push"]["branches"] == ["main"] and "tags" not in events["push"]


def test_required_test_context_is_an_aggregator_over_all_jobs():
    jobs = workflow("ci.yml")["jobs"]
    result = jobs["test"]
    assert result["if"] == "always()"
    expected = {
        "lint-format",
        "fast-tests",
        "browser-tests",
        "external-validation",
        "corpus-gates",
        "packaging-gate",
        "remaining-slow",
    }
    assert expected <= set(result["needs"])
    assert set(result["needs"]) == set(jobs) - {"test"}
    assert not any(job.get("continue-on-error") for job in jobs.values())
    # Each dependency must feed the loop that exits on a non-success result.
    (gate,) = [step for step in result["steps"] if "for result in" in step.get("run", "")]
    assert not gate.get("continue-on-error") and not gate.get("if")
    body = " ".join(" ".join(_strip_shell_comment(line) for line in gate["run"].splitlines()).split())
    loop = re.search(r"for result in (.*?); do (.*?) done\b", body)
    assert loop
    bindings = {**result.get("env", {}), **gate.get("env", {})}
    used = re.findall(r"\$([A-Za-z_][A-Za-z_0-9]*)", loop[1])
    assert {bindings[key] for key in used} == {"${{ needs." + name + ".result }}" for name in result["needs"]}
    failure = re.search(r'if \[ "\$result" != "success" \]; then (.*?) fi\b', loop[2])
    assert failure and re.search(r"\bexit [1-9]\d*\b", failure[1])


@pytest.mark.parametrize("name", ["corpus-parity.yml", "newest-python.yml"])
def test_weekly_failures_reach_the_issue_tracker(name):
    data = workflow(name)
    assert triggers(name)["schedule"]
    for job in data["jobs"].values():
        assert job["permissions"]["issues"] == "write"
        assert any(step.get("if") == "failure()" and "gh issue create" in step.get("run", "") for step in job["steps"])


_COMMAND_SEPARATOR = re.compile(r"&&|\|\||;|\|")
_RESOLVING_SUBCOMMANDS = {"sync", "export", "run"}
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _strip_shell_comment(line: str) -> str:
    quote = None
    for index, char in enumerate(line):
        if quote is not None:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _logical_commands(block: str) -> list[str]:
    joined = block.replace("\\\n", " ")
    commands: list[str] = []
    for raw_line in joined.splitlines():
        line = _strip_shell_comment(raw_line)
        if line.strip():
            commands.extend(_COMMAND_SEPARATOR.split(line))
    return commands


def _uv_resolving_subcommand(command: str) -> tuple[str, bool] | None:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    index = 0
    while index < len(tokens) and _ENV_ASSIGNMENT.match(tokens[index]):
        index += 1
    if index >= len(tokens) or tokens[index] != "uv":
        return None
    index += 1
    if index >= len(tokens):
        return None
    if tokens[index].startswith("-"):
        resolving = [token for token in tokens[index:] if token in _RESOLVING_SUBCOMMANDS]
        return (resolving[0], False) if resolving else None
    if tokens[index] not in _RESOLVING_SUBCOMMANDS:
        return None
    subcommand = tokens[index]
    return (subcommand, tokens[index + 1 : index + 2] == ["--locked"])


def _is_slow_marker(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "slow"
        and isinstance(node.value, ast.Attribute)
        and (node.value.attr == "mark")
    )


def commands(filename):
    for job in workflow(filename)["jobs"].values():
        for step in job["steps"]:
            yield from _logical_commands(step.get("run", ""))


def test_every_uv_command_resolves_from_the_committed_lockfile():
    for path in [*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")]:
        for command in commands(path.name):
            # PDF cache steps run uv inside a command substitution.
            for nested in re.finditer(r"\$\(uv\s+(?:run|sync|export)\s+(\S+)", command):
                assert nested[1] == "--locked", f"{path.name}: {command}"
            invocation = _uv_resolving_subcommand(command)
            if invocation:
                assert invocation[1], f"{path.name}: use uv {invocation[0]} --locked in {command}"


def test_every_slow_module_is_run_once():
    expected = {
        path.name
        for path in Path(__file__).parent.glob("test_*.py")
        if any(_is_slow_marker(n) for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
    }
    assert expected
    selected = Counter()
    parity = "test_govinfo_corpus_parity.py"
    for filename in ("ci.yml", "corpus-parity.yml"):
        for command in commands(filename):
            if not re.match(r"^\s*uv run .*?\bpytest\s", command):
                continue
            args = shlex.split(command)
            if "-m" not in args or args[args.index("-m") + 1] != "slow":
                continue
            modules = [Path(arg).name for arg in args if arg.endswith(".py")]
            if filename == "corpus-parity.yml":
                assert modules == [parity] and "--run-network" in args
            else:
                assert parity not in modules
            selected.update(modules)
    assert selected[parity] == 1
    assert selected == Counter(expected)
