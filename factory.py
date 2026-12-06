"""Generate and validate Click feature-development tasks for Harbor."""

import ast
from datetime import datetime, timezone
import difflib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import click


REPOSITORY = "https://github.com/pallets/click.git"
BASE_COMMIT = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"
PYTHON_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
ROOT = Path(__file__).resolve().parent


def run(command, *, cwd=None, log=None, deadline=None):
    timeout = None if deadline is None else deadline - time.time()
    if timeout is not None and timeout <= 0:
        raise click.ClickException("Generation time budget reached; completed outputs are preserved.")
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w") as stream:
            try:
                result = subprocess.run(command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise click.ClickException(f"Generation time budget reached; see {log}") from None
        if result.returncode:
            raise click.ClickException(f"Command failed ({result.returncode}); see {log}")
        return ""
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    if result.returncode:
        raise click.ClickException(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")


def dockerfile():
    return f"""FROM {PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates less && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN git init . && git remote add origin {REPOSITORY} && git fetch --depth 1 origin {BASE_COMMIT} && git checkout --detach FETCH_HEAD
RUN pip install --no-cache-dir 'flit_core==3.12.0' 'pytest==9.2.0' && pip install --no-build-isolation --no-deps -e .
ENV PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src
"""


def check_repository(repo):
    commit = run(["git", "rev-parse", "HEAD"], cwd=repo)
    if commit != BASE_COMMIT:
        raise click.ClickException(f"Use Click 8.5.1 at {BASE_COMMIT}; found {commit}")
    if run(["git", "status", "--porcelain"], cwd=repo):
        raise click.ClickException("The baseline checkout must be unmodified.")


def check_baseline(repo, output, deadline=None):
    check_repository(repo)
    environment = output / "baseline"
    environment.mkdir(parents=True, exist_ok=True)
    (environment / "Dockerfile").write_text(dockerfile())
    image = f"click-factory-base:{BASE_COMMIT[:12]}"
    click.echo("Building the pinned Click environment...")
    run(["docker", "build", "-t", image, str(environment)], log=environment / "build.log", deadline=deadline)
    click.echo("Checking the standard upstream suite on the unchanged baseline...")
    run([
        "docker", "run", "--rm", "--network", "none",
        "-v", f"{environment.resolve()}:/evidence", image,
        "python", "-m", "pytest", "tests", "-q", "--tb=short",
        "--junitxml=/evidence/baseline.xml",
    ], log=environment / "baseline.log", deadline=deadline)
    write_json(environment / "provenance.json", {
        "repository": REPOSITORY, "base_commit": BASE_COMMIT,
        "python_image": PYTHON_IMAGE, "checked_at": datetime.now(timezone.utc).isoformat(),
    })
    click.echo("Baseline passed.")


def package_task(repo, destination, spec, tests, edits):
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,60}", spec["id"]):
        raise click.ClickException("Generated task ID must be a short lowercase slug.")
    ast.parse(tests)
    original, modified = {}, {}
    for edit in edits:
        path = Path(edit["path"])
        if path.is_absolute() or ".." in path.parts or path.parts[:2] != ("src", "click"):
            raise click.ClickException(f"Reference edit outside Click source: {path}")
        source = (repo / path).resolve()
        if not source.is_relative_to((repo / "src/click").resolve()) or not source.is_file():
            raise click.ClickException(f"Invalid reference source file: {path}")
        key = path.as_posix()
        if key not in original:
            original[key] = modified[key] = source.read_text()
        if not edit["old"] or modified[key].count(edit["old"]) != 1:
            raise click.ClickException(f"Reference edit must match exactly once in {path}")
        modified[key] = modified[key].replace(edit["old"], edit["new"], 1)
    patch = "".join(
        "".join(difflib.unified_diff(
            original[path].splitlines(keepends=True), content.splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}",
        )) for path, content in modified.items()
    )
    if not patch:
        raise click.ClickException("Reference implementation did not change any source.")
    for folder in ("environment", "solution", "tests"):
        (destination / folder).mkdir(parents=True, exist_ok=True)
    (destination / "instruction.md").write_text(spec["instruction"].strip() + "\n")
    (destination / "environment/Dockerfile").write_text(dockerfile())
    (destination / "environment/docker-compose.yaml").write_text(
        "services:\n  main:\n    network_mode: none\n"
    )
    (destination / "solution/solution.patch").write_text(patch)
    (destination / "solution/solve.sh").write_text(
        "#!/bin/bash\nset -euo pipefail\ncd /app\ngit apply /solution/solution.patch\n"
    )
    (destination / "tests/test_feature.py").write_text(tests)
    shutil.copyfile(ROOT / "verify.py", destination / "tests/verify.py")
    (destination / "tests/test.sh").write_text(
        "#!/bin/bash\nset -euo pipefail\npython /tests/verify.py\n"
    )
    (destination / "task.toml").write_text(f'''schema_version = "1.4"

[metadata]
name = {json.dumps(spec["id"])}
title = {json.dumps(spec["title"])}
repository = "{REPOSITORY}"
base_commit = "{BASE_COMMIT}"
license = "BSD-3-Clause"
category = "feature-development"

[verifier]
timeout_sec = 300

[agent]
timeout_sec = 600

[environment]
build_timeout_sec = 600
network_mode = "no-network"
cpus = 2
memory_mb = 2048
''')
    for script in ("solution/solve.sh", "tests/test.sh"):
        (destination / script).chmod(0o755)
    run(["git", "apply", "--check", str((destination / "solution/solution.patch").resolve())], cwd=repo)


def harbor_check(task, agent, evidence, deadline=None):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    click.echo(f"{task.name}: Harbor {agent} check...")
    job_name = f"{task.name}-{agent}-{timestamp}"
    run([
        str(Path(sys.executable).parent / "harbor"), "run", "-p", str(task.resolve()),
        "-a", agent, "-k", "1", "-n", "1", "-o", str(evidence.resolve()),
        "--job-name", job_name, "-y",
    ], log=evidence / f"{job_name}.log", deadline=deadline)
    candidates = list((evidence / job_name).glob("*/verifier/report.json"))
    if len(candidates) != 1:
        raise click.ClickException(f"Harbor did not produce a verifier report; inspect {evidence / job_name}")
    report = json.loads(candidates[0].read_text())
    summary = evidence / job_name / "result.json"
    if not summary.exists():
        raise click.ClickException("Harbor did not produce its job result.")
    stats = json.loads(summary.read_text())["stats"]
    means = [metric["mean"] for evaluation in stats["evals"].values()
             for metric in evaluation["metrics"]]
    if stats["n_completed_trials"] != 1 or stats["n_errored_trials"] or means != [report["reward"]]:
        raise click.ClickException(f"Harbor job failed or disagrees with the verifier; inspect {summary}")
    return report


def validate_task(task, evidence, deadline=None):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    write_json(task / "validation.json", {"accepted": False, "started_at": timestamp})
    reports = {}
    for agent in ("nop", "oracle"):
        reports[agent] = harbor_check(task, agent, evidence, deadline=deadline)
    baseline, oracle = reports["nop"], reports["oracle"]
    regression_before = {c["nodeid"]: c["status"] for c in baseline["regression"]["cases"]}
    regression_after = {c["nodeid"]: c["status"] for c in oracle["regression"]["cases"]}
    feature_before = {c["nodeid"] for c in baseline["feature"]["cases"]}
    feature_after = {c["nodeid"] for c in oracle["feature"]["cases"]}
    accepted = (
        all(report["regression_ok"] and report["valid_features"] for report in reports.values())
        and baseline["reward"] == 0.0 and oracle["reward"] == 1.0
        and regression_before == regression_after
        and feature_before == feature_after
    )
    result = {"accepted": accepted, "checked_at": timestamp, **reports}
    write_json(task / "validation.json", result)
    if not accepted:
        raise click.ClickException(f"{task.name} failed the validation matrix; see {task / 'validation.json'}")
    write_json(task / "tests/fail_to_pass.json", sorted(feature_before))
    write_json(task / "tests/pass_to_pass.json", sorted(
        nodeid for nodeid, status in regression_before.items() if status == "passed"
    ))
    click.echo(f"{task.name}: matrix passed — baseline 0.0, oracle 1.0; {len(feature_before)} feature tests.")
    return result


def mutation_detected(reference, mutation):
    return (
        mutation["regression_ok"] and mutation["valid_features"] and mutation["reward"] < 1.0
        and {c["nodeid"]: c["status"] for c in mutation["regression"]["cases"]}
            == {c["nodeid"]: c["status"] for c in reference["regression"]["cases"]}
        and {c["nodeid"] for c in mutation["feature"]["cases"]}
            == {c["nodeid"] for c in reference["feature"]["cases"]}
    )


@click.group()
def cli():
    """Build reproducible AI coding benchmarks from the Click repository."""


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--output", type=click.Path(path_type=Path), default="output")
def baseline(repo, output):
    """Build the pinned environment and prove the unmodified upstream tests pass."""
    check_baseline(repo.resolve(), output.resolve())


@cli.command()
@click.argument("task", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--evidence", type=click.Path(path_type=Path), default="output/harbor")
def validate(task, evidence):
    """Recheck nop/oracle and any saved mutation without model credentials."""
    task, evidence = task.resolve(), evidence.resolve()
    reference = validate_task(task, evidence)
    mutation_path = task / "mutation.json"
    if not mutation_path.exists():
        return
    mutation = json.loads(mutation_path.read_text())
    mutation["caught"] = False
    write_json(mutation_path, mutation)
    with tempfile.TemporaryDirectory(prefix="click-factory-mutation-", dir=evidence) as temporary:
        mutant = Path(temporary) / task.name
        shutil.copytree(task, mutant)
        write_json(mutant / "solution/mutation-edits.json", mutation["edits"])
        script = mutant / "solution/solve.sh"
        with script.open("a") as stream:
            stream.write("""python - <<'PY'
import json
from pathlib import Path
for edit in json.loads(Path('/solution/mutation-edits.json').read_text()):
    path = (Path('/app') / edit['path']).resolve()
    assert path.is_relative_to(Path('/app/src/click'))
    source = path.read_text()
    assert edit['old'] and source.count(edit['old']) == 1
    path.write_text(source.replace(edit['old'], edit['new'], 1))
PY
""")
        report = harbor_check(mutant, "oracle", evidence / "mutation")
    mutation.update(caught=mutation_detected(reference["oracle"], report), report=report)
    write_json(mutation_path, mutation)
    if not mutation["caught"]:
        raise click.ClickException("Saved behavioural mutation was not validly detected.")
    click.echo(f"{task.name}: saved behavioural mutation detected.")


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--output", type=click.Path(path_type=Path), default="output")
@click.option("--resume", is_flag=True, help="Reuse completed, unchanged generation stages.")
@click.option("--max-calls", type=click.IntRange(1, 40), default=40, show_default=True)
@click.option("--max-minutes", type=click.IntRange(1, 120), default=120, show_default=True)
def generate(repo, output, resume, max_calls, max_minutes):
    """Generate five independently reviewed and validated feature tasks with Codex."""
    from generation import generate_tasks
    generate_tasks(repo.resolve(), output.resolve(), resume, max_calls, max_minutes)


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--output", type=click.Path(path_type=Path), default="ui-output", show_default=True)
@click.option("--port", type=click.IntRange(1024, 65535), default=8765, show_default=True)
def serve(repo, output, port):
    """Open a local visual interface for generation and task inspection."""
    from ui import serve_ui
    serve_ui(repo.resolve(), output.resolve(), port)


if __name__ == "__main__":
    cli()
