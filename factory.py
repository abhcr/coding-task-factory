"""Generate and validate Python feature-development tasks for Harbor."""

import ast
import configparser
from datetime import datetime, timezone
import difflib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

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


def repository_profile(repo, scope=None):
    commit = check_repository(repo)
    entries = run(["git", "ls-files", "--stage", "-z"], cwd=repo).split("\0")
    files = {entry.split("\t", 1)[1] for entry in entries if entry.startswith("100644 ") or entry.startswith("100755 ")}
    click.echo("Discovery: reading tracked paths and package/test configuration...", err=True)
    if commit == BASE_COMMIT and scope is None:
        return {"name": "click", "repository": REPOSITORY, "base_commit": commit,
                "license": "BSD-3-Clause", "scope": "src/click", "test_path": "tests",
                "source_files": [f"src/click/{name}.py" for name in (
                    "types", "core", "formatting", "shell_completion", "testing")],
                "test_extra": None, "test_requirements": [], "pythonpath": "/app/src"}
    if "pyproject.toml" not in files:
        raise click.ClickException("Requires a root pyproject.toml with [project] and [build-system].")
    def read_config(name):
        path = repo / name
        if path.is_symlink() or path.stat().st_size > 65536:
            raise click.ClickException(f"Configuration must be a regular file under 64 KiB: {name}")
        return path.read_text()
    try:
        metadata = tomllib.loads(read_config("pyproject.toml"))
        project = metadata.get("project", {})
        if not project.get("name") or not metadata.get("build-system", {}).get("build-backend"):
            raise click.ClickException("Requires declared [project].name and [build-system].build-backend.")
        testpaths = []
        for name in ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"):
            if name not in files:
                continue
            if name.endswith(".toml"):
                table = metadata.get("tool", {}).get("pytest") if name == "pyproject.toml" else tomllib.loads(read_config(name)).get("pytest", {})
                if table is None:
                    continue
                testpaths = table.get("ini_options", table).get("testpaths", [])
                break
            else:
                section = "tool:pytest" if name == "setup.cfg" else "pytest"
                config = configparser.ConfigParser(interpolation=None)
                config.read_string(read_config(name))
                if config.has_section(section) or name in ("pytest.ini", ".pytest.ini"):
                    testpaths = config.get(section, "testpaths", fallback="").split() if config.has_section(section) else []
                    break
    except (tomllib.TOMLDecodeError, configparser.Error, UnicodeError) as error:
        raise click.ClickException(f"Cannot read project/test configuration: {error}") from None
    if isinstance(testpaths, str):
        testpaths = testpaths.split()
    if not testpaths:
        testpaths = [name for name in ("tests", "test") if any(f.startswith(name + "/") for f in files)]
    if len(testpaths) != 1 or not re.fullmatch(r"[A-Za-z0-9_./-]+", testpaths[0]) or ".." in Path(testpaths[0]).parts or Path(testpaths[0]).is_absolute():
        raise click.ClickException("Requires one relative pytest test directory (testpaths); ambiguous layouts need explicit project configuration.")
    test_path = Path(testpaths[0]).as_posix()
    test_files = sorted(f for f in files if f.startswith(test_path + "/") and Path(f).name.startswith("test_") and f.endswith(".py"))
    if not test_files or test_path == ".":
        raise click.ClickException("Requires a separate test directory with test_*.py tests.")
    if f"{test_path}/test_factory_feature.py" in files:
        raise click.ClickException("The reserved test_factory_feature.py filename already exists.")
    packages = {f.split("/")[0] for f in files if f.count("/") == 1 and f.endswith("/__init__.py")}
    sources = sorted(f for f in files if f.endswith(".py") and
        (f.startswith("src/") or f.split("/")[0] in packages or "/" not in f) and
        not any(part in {"tests", "test", "docs", "examples", "vendor", "vendored"} for part in Path(f).parts) and
        not f.startswith(test_path + "/") and Path(f).name not in {"setup.py", "conftest.py"} and
        not Path(f).name.startswith("test_"))
    if scope:
        scope = Path(scope).as_posix().rstrip("/")
        if Path(scope).is_absolute() or ".." in Path(scope).parts:
            raise click.ClickException("--scope must be a relative source file or directory.")
        sources = [f for f in sources if scope == "." or f == scope or f.startswith(scope + "/")]
    if not sources or len(sources) > 24:
        raise click.ClickException(f"Found {len(sources)} source files; use --scope to select 1–24 Python source files.")
    if any((repo / f).is_symlink() or not (repo / f).resolve().is_relative_to(repo.resolve()) for f in sources + test_files):
        raise click.ClickException("Source and test files must stay inside the checkout without symlinks.")
    if sum((repo / f).stat().st_size for f in sources) > 262144:
        raise click.ClickException("Source scope exceeds 256 KiB; choose a smaller --scope.")
    repository = run(["git", "remote", "get-url", "origin"], cwd=repo)
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9_./~-]+", repository):
        raise click.ClickException("Origin must be a credential-free public HTTPS Git URL, without query strings or fragments.")
    extras = project.get("optional-dependencies", {})
    test_extra = next((name for name in ("test", "tests") if name in extras), None)
    groups = metadata.get("dependency-groups", {})
    requirements = next((groups[name] for name in ("test", "tests") if name in groups), []) if not test_extra else []
    if any(not isinstance(item, str) or item.startswith("-") or "\n" in item or "\r" in item for item in requirements):
        raise click.ClickException("Test dependency groups must be flat requirement lists; include-group needs explicit setup.")
    license_value = project.get("license", "unspecified")
    return {"name": project["name"], "repository": repository, "base_commit": commit,
            "license": license_value if isinstance(license_value, str) else "unspecified",
            "scope": scope, "source_files": sources, "test_path": test_path,
            "test_extra": test_extra, "test_requirements": requirements,
            "pythonpath": "/app/src" if all(f.startswith("src/") for f in sources) else "/app"}


def dockerfile(profile):
    install = "pip install --no-cache-dir 'flit_core==3.12.0' 'pytest==9.2.0' && pip install --no-build-isolation --no-deps -e ."
    if profile["base_commit"] != BASE_COMMIT:
        target = f".[{profile['test_extra']}]" if profile["test_extra"] else "."
        install = "pip install --no-cache-dir pytest==9.2.0 " + shlex.join([*profile["test_requirements"], "-e", target])
    plugin_env = "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 " if profile["base_commit"] == BASE_COMMIT else ""
    return f"""FROM {PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates less && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN git init . && git remote add origin {shlex.quote(profile['repository'])} && git fetch --depth 1 origin {profile['base_commit']} && git checkout --detach FETCH_HEAD
RUN {install}
ENV {plugin_env}PYTHONDONTWRITEBYTECODE=1 PYTHONPATH={profile['pythonpath']}
"""


def check_repository(repo, expected=None):
    commit = run(["git", "rev-parse", "HEAD"], cwd=repo)
    if expected and commit != expected:
        raise click.ClickException("Repository commit changed; start a new output directory.")
    if run(["git", "status", "--porcelain"], cwd=repo):
        raise click.ClickException("The baseline checkout must be unmodified.")
    return commit


def check_baseline(repo, output, deadline=None, profile=None):
    profile = profile or repository_profile(repo)
    check_repository(repo, profile["base_commit"])
    environment = output / "baseline"
    environment.mkdir(parents=True, exist_ok=True)
    (environment / "Dockerfile").write_text(dockerfile(profile))
    write_json(output / "repository.json", profile)
    image = f"task-factory-base:{profile['base_commit'][:12]}"
    click.echo(f"Building the pinned {profile['name']} environment...")
    run(["docker", "build", "-t", image, str(environment)], log=environment / "build.log", deadline=deadline)
    click.echo("Checking the standard upstream suite on the unchanged baseline...")
    run([
        "docker", "run", "--rm", "--network", "none",
        "-v", f"{environment.resolve()}:/evidence", image,
        "python", "-m", "pytest", profile["test_path"], "-q", "--tb=short",
        "--junitxml=/evidence/baseline.xml",
    ], log=environment / "baseline.log", deadline=deadline)
    write_json(environment / "provenance.json", {
        "repository": profile["repository"], "base_commit": profile["base_commit"],
        "python_image": PYTHON_IMAGE, "checked_at": datetime.now(timezone.utc).isoformat(),
    })
    click.echo("Baseline passed.")


def package_task(repo, destination, spec, tests, edits, profile=None):
    profile = profile or repository_profile(repo)
    check_repository(repo, profile["base_commit"])
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,60}", spec["id"]):
        raise click.ClickException("Generated task ID must be a short lowercase slug.")
    ast.parse(tests)
    original, modified = {}, {}
    for edit in edits:
        path = Path(edit["path"])
        if path.as_posix() not in profile["source_files"]:
            raise click.ClickException(f"Reference edit outside selected source: {path}")
        source = (repo / path).resolve()
        if not source.is_relative_to(repo.resolve()) or not source.is_file() or (repo / path).is_symlink():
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
    (destination / "environment/Dockerfile").write_text(dockerfile(profile))
    (destination / "environment/docker-compose.yaml").write_text(
        "services:\n  main:\n    network_mode: none\n"
    )
    (destination / "solution/solution.patch").write_text(patch)
    (destination / "solution/solve.sh").write_text(
        "#!/bin/bash\nset -euo pipefail\ncd /app\ngit apply /solution/solution.patch\n"
    )
    (destination / "tests/test_feature.py").write_text(tests)
    shutil.copyfile(ROOT / "verify.py", destination / "tests/verify.py")
    write_json(destination / "tests/repository.json", profile)
    (destination / "tests/test.sh").write_text(
        "#!/bin/bash\nset -euo pipefail\npython /tests/verify.py\n"
    )
    (destination / "task.toml").write_text(f'''schema_version = "1.4"

[metadata]
name = {json.dumps(spec["id"])}
title = {json.dumps(spec["title"])}
repository = {json.dumps(profile["repository"])}
base_commit = "{profile['base_commit']}"
license = {json.dumps(profile["license"])}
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
    """Build validated AI coding benchmarks from compatible Python repositories."""


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--scope", help="Limit indexing and edits to a relative source file or directory.")
def inspect(repo, scope):
    """Discover repository structure without running code or calling a model."""
    from generation import source_index
    profile = repository_profile(repo.resolve(), scope)
    symbols, index = source_index(repo.resolve(), profile)
    click.echo(json.dumps({**profile, "indexed_symbols": len(symbols),
                          "index_characters": len(index), "baseline_verified": False}, indent=2))


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--output", type=click.Path(path_type=Path), default="output")
@click.option("--scope", help="Limit indexing and edits to a relative source file or directory.")
def baseline(repo, output, scope):
    """Build the pinned environment and prove the unmodified upstream tests pass."""
    check_baseline(repo.resolve(), output.resolve(), profile=repository_profile(repo.resolve(), scope))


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
    with tempfile.TemporaryDirectory(prefix="task-factory-mutation-", dir=evidence) as temporary:
        mutant = Path(temporary) / task.name
        shutil.copytree(task, mutant)
        profile = task / "tests/repository.json"
        write_json(mutant / "solution/mutation-edits.json", {
            "edits": mutation["edits"],
            "source_files": json.loads(profile.read_text())["source_files"] if profile.exists() else None,
        })
        script = mutant / "solution/solve.sh"
        with script.open("a") as stream:
            stream.write("""python - <<'PY'
import json
from pathlib import Path
mutation = json.loads(Path('/solution/mutation-edits.json').read_text())
allowed = mutation['source_files']
for edit in mutation['edits']:
    path = (Path('/app') / edit['path']).resolve()
    assert path.is_relative_to(Path('/app')) and (edit['path'] in allowed if allowed is not None else path.is_relative_to(Path('/app/src/click')))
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
@click.option("--scope", help="Limit indexing and edits to a relative source file or directory.")
@click.option("--backend", type=click.Choice(["codex", "openai"]), default="codex", show_default=True)
@click.option("--model", help="Model ID; required for the OpenAI API backend.")
@click.option("--api-key-stdin", is_flag=True, help="Read the API key from stdin instead of OPENAI_API_KEY.")
def generate(repo, output, resume, max_calls, max_minutes, scope, backend, model, api_key_stdin):
    """Generate five independently reviewed and validated feature tasks."""
    api_key = os.environ.pop("OPENAI_API_KEY", None)
    if backend == "openai":
        if not model or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", model) or model.startswith("sk-"):
            raise click.ClickException("Supply an API model ID with --model.")
        if api_key_stdin:
            api_key = sys.stdin.readline(4098).strip()
        if not api_key or not re.fullmatch(r"[!-~]{1,4096}", api_key):
            raise click.ClickException("Provide OPENAI_API_KEY or use --api-key-stdin. The key is never saved by the factory.")
    elif api_key_stdin:
        raise click.ClickException("--api-key-stdin requires --backend openai.")
    from generation import generate_tasks
    generate_tasks(repo.resolve(), output.resolve(), resume, max_calls, max_minutes, scope,
                   backend, model, api_key if backend == "openai" else None)


@cli.command()
@click.option("--repo", type=click.Path(exists=True, file_okay=False, path_type=Path), required=True)
@click.option("--output", type=click.Path(path_type=Path), default="ui-output", show_default=True)
@click.option("--port", type=click.IntRange(1024, 65535), default=8765, show_default=True)
@click.option("--scope", help="Limit indexing and edits to a relative source file or directory.")
def serve(repo, output, port, scope):
    """Open a local visual interface for generation and task inspection."""
    from ui import serve_ui
    serve_ui(repo.resolve(), output.resolve(), port, scope)


if __name__ == "__main__":
    cli()
