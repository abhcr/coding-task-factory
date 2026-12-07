import copy
import io
import json
from pathlib import Path
import subprocess
import time

import click
import pytest
from click.testing import CliRunner

import factory
import generation
import verify


def report(feature_status, regression_status="passed", valid=True):
    return {
        "regression_ok": regression_status in ("passed", "skipped"),
        "valid_features": valid,
        "reward": 1.0 if feature_status == "passed" else 0.0,
        "regression": {"exit_code": 0, "cases": [{"nodeid": "tests/test_old.py::test_old", "status": regression_status}]},
        "feature": {"exit_code": int(feature_status != "passed"), "cases": [{"nodeid": "tests/test_factory_feature.py::test_new", "status": feature_status}]},
    }


@pytest.mark.parametrize("baseline,oracle,accepted", [
    (report("failure"), report("passed"), True),
    (report("passed"), report("passed"), False),
    (report("failure"), report("failure"), False),
    (report("error", valid=False), report("passed"), False),
    (report("failure"), report("passed", "skipped"), False),
])
def test_required_validation_matrix(tmp_path, monkeypatch, baseline, oracle, accepted):
    task = tmp_path / "task"
    task.mkdir()
    monkeypatch.setattr(factory, "harbor_check", lambda task, agent, evidence, deadline=None: copy.deepcopy(
        baseline if agent == "nop" else oracle))
    if accepted:
        result = factory.validate_task(task, tmp_path / "evidence")
        assert result["accepted"]
        assert json.loads((task / "tests/fail_to_pass.json").read_text()) == ["tests/test_factory_feature.py::test_new"]
    else:
        with pytest.raises(click.ClickException, match="failed the validation matrix"):
            factory.validate_task(task, tmp_path / "evidence")
        assert not json.loads((task / "validation.json").read_text())["accepted"]


def test_missing_report_invalidates_previous_acceptance(tmp_path, monkeypatch):
    task = tmp_path / "task"
    task.mkdir()
    factory.write_json(task / "validation.json", {"accepted": True})
    def failure(*args, **kwargs):
        raise click.ClickException("No verifier report")
    monkeypatch.setattr(factory, "harbor_check", failure)
    with pytest.raises(click.ClickException):
        factory.validate_task(task, tmp_path / "evidence")
    assert not json.loads((task / "validation.json").read_text())["accepted"]


@pytest.mark.parametrize("completed,errors,mean,accepted", [
    (1, 0, 1.0, True), (1, 1, 1.0, False), (0, 0, 1.0, False), (1, 0, 0.0, False),
])
def test_harbor_job_must_agree_with_verifier(tmp_path, monkeypatch, completed, errors, mean, accepted):
    evidence = tmp_path / "evidence"
    def fake_run(command, **kwargs):
        job = command[command.index("--job-name") + 1]
        factory.write_json(evidence / job / "trial/verifier/report.json", report("passed"))
        factory.write_json(evidence / job / "result.json", {"stats":{
            "n_completed_trials":completed,"n_errored_trials":errors,
            "evals":{"oracle":{"metrics":[{"mean":mean}]}}}})
    monkeypatch.setattr(factory, "run", fake_run)
    if accepted:
        assert factory.harbor_check(tmp_path / "task", "oracle", evidence)["reward"] == 1.0
    else:
        with pytest.raises(click.ClickException, match="failed or disagrees"):
            factory.harbor_check(tmp_path / "task", "oracle", evidence)


@pytest.mark.parametrize("path,old", [("../secret.py", "x"), ("src/click/a.py", "missing"), ("src/click/a.py", "x")])
def test_untrusted_patch_paths_and_ambiguous_anchors(tmp_path, monkeypatch, path, old):
    repo = tmp_path / "repo"
    (repo / "src/click").mkdir(parents=True)
    (repo / "src/click/a.py").write_text("x = 'x'\n")
    spec = {"id": "example-task", "title": "Example", "instruction": "Example"}
    profile = {"base_commit": factory.BASE_COMMIT, "source_files": ["src/click/a.py"]}
    monkeypatch.setattr(factory, "check_repository", lambda *args: None)
    with pytest.raises(click.ClickException):
        factory.package_task(repo, tmp_path / "package", spec, "def test_feature(): pass\n",
                             [{"path": path, "old": old, "new": "y"}], profile)
    assert (repo / "src/click/a.py").read_text() == "x = 'x'\n"


def test_verifier_distinguishes_collection_errors(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        xml = next(value.split("=", 1)[1] for value in command if value.startswith("--junitxml="))
        Path(xml).write_text('<testsuites><testsuite><testcase classname="tests.test_new" name="test_new" file="tests/test_new.py"><error message="import failed"/></testcase></testsuite></testsuites>')
        return subprocess.CompletedProcess(command, 2)
    monkeypatch.setattr(verify.subprocess, "run", fake_run)
    result = verify.run_suite("feature", ["tests/test_new.py"], tmp_path)
    assert result["exit_code"] == 2
    assert result["cases"] == [{"nodeid": "tests/test_new.py::test_new", "status": "error"}]


def fake_run_state(tmp_path):
    return {"repo": tmp_path, "private": tmp_path / "private", "output": tmp_path / "output",
            "max_calls": 3, "deadline": time.time() + 60,
            "profile": {"name": "example", "base_commit": factory.BASE_COMMIT,
                        "source_files": ["example.py"], "test_path": "tests"},
            "state": {"model": "test-model", "effort": "medium", "calls": 0, "calls_metadata": []}}


@pytest.fixture
def python_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src/example").mkdir(parents=True)
    (repo / "checks").mkdir()
    (repo / "docs").mkdir()
    (repo / "pyproject.toml").write_text('''[project]
name = "example"
version = "1.0"
[project.optional-dependencies]
test = ["pytest"]
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
[tool.pytest.ini_options]
testpaths = ["checks"]
''')
    (repo / "src/example/__init__.py").write_text("from .numbers import double\n")
    (repo / "src/example/numbers.py").write_text("def double(value):\n    return value * 2\n")
    (repo / "checks/test_numbers.py").write_text("from example import double\n\ndef test_double():\n    assert double(2) == 4\n")
    (repo / "docs/large.txt").write_text("Do not read this unrelated document.\n" * 20000)
    factory.run(["git", "init", "-q"], cwd=repo)
    factory.run(["git", "remote", "add", "origin", "https://example.org/owner/example.git"], cwd=repo)
    factory.run(["git", "add", "."], cwd=repo)
    factory.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "Fixture"], cwd=repo)
    return repo


def test_repository_discovery_reads_only_bounded_config_and_source(python_repo, monkeypatch):
    opened = []
    original = Path.open
    def tracked_open(path, *args, **kwargs):
        opened.append(path.relative_to(python_repo).as_posix())
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", tracked_open)
    profile = factory.repository_profile(python_repo)
    symbols, index = generation.source_index(python_repo, profile)
    assert profile["name"] == "example" and profile["test_path"] == "checks"
    assert profile["test_extra"] == "test"
    assert profile["source_files"] == ["src/example/__init__.py", "src/example/numbers.py"]
    assert "src/example/numbers.py:double" in symbols and "double(value)" in index
    assert set(opened) == {"pyproject.toml", *profile["source_files"]}


@pytest.mark.parametrize("change,message", [
    ("dirty", "unmodified"),
    ("credentials", "credential-free"),
    ("size", "256 KiB"),
    ("count", "1–24"),
    ("testpaths", "one relative"),
    ("group", "flat requirement"),
    ("reserved", "reserved"),
])
def test_incompatible_repositories_fail_before_generation(python_repo, change, message):
    project = python_repo / "pyproject.toml"
    if change == "dirty":
        project.write_text(project.read_text() + "\n# changed\n")
    elif change == "credentials":
        factory.run(["git", "remote", "set-url", "origin", "https://user:fake-password@example.org/repo.git"], cwd=python_repo)
    elif change == "size":
        (python_repo / "src/example/oversize.py").write_text("# comment\n" * 27000)
    elif change == "count":
        for number in range(25):
            (python_repo / f"src/example/extra_{number}.py").write_text("value = 1\n")
    elif change == "testpaths":
        project.write_text(project.read_text().replace('["checks"]', '["checks", "integration"]'))
    elif change == "group":
        project.write_text(project.read_text().replace('[project.optional-dependencies]\ntest = ["pytest"]\n', '') + '\n[dependency-groups]\ntests = [{include-group = "dev"}]\n')
    elif change == "reserved":
        (python_repo / "checks/test_factory_feature.py").write_text("def test_existing(): pass\n")
    if change != "dirty":
        factory.run(["git", "add", "."], cwd=python_repo)
        factory.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "Change", "--allow-empty"], cwd=python_repo)
    with pytest.raises(click.ClickException, match=message):
        factory.repository_profile(python_repo)
    if change in {"size", "count"}:
        assert factory.repository_profile(python_repo, "src/example/numbers.py")["source_files"] == ["src/example/numbers.py"]


def test_generic_package_preserves_pin_scope_and_test_directory(python_repo, tmp_path):
    profile = factory.repository_profile(python_repo)
    task = tmp_path / "package"
    spec = {"id": "example-feature", "title": "Multiplier", "instruction": "Allow an explicit factor."}
    edit = {"path": "src/example/numbers.py", "old": "def double(value):\n    return value * 2\n",
            "new": "def double(value, factor=2):\n    return value * factor\n"}
    factory.package_task(python_repo, task, spec, "def test_feature():\n    assert True\n", [edit], profile)
    assert (python_repo / edit["path"]).read_text() == edit["old"]
    assert json.loads((task / "tests/repository.json").read_text())["test_path"] == "checks"
    dockerfile = (task / "environment/Dockerfile").read_text()
    assert profile["base_commit"] in dockerfile and "-e '.[test]'" in dockerfile
    assert "pallets/click" not in dockerfile
    for path in ("checks/test_numbers.py", "../outside.py"):
        with pytest.raises(click.ClickException, match="outside selected source"):
            factory.package_task(python_repo, task, spec, "def test_feature(): pass\n", [{**edit, "path": path}], profile)


def test_resume_rejects_changed_repository_scope(python_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(generation, "ROOT", tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-config"))
    profile = factory.repository_profile(python_repo)
    output = tmp_path / "output"
    generation.start_run(python_repo, output, False, 40, 120, profile)
    assert generation.start_run(python_repo, output, True, 40, 120, profile)["state"]["calls"] == 0
    scoped = factory.repository_profile(python_repo, "src/example/numbers.py")
    with pytest.raises(click.ClickException, match="changed"):
        generation.start_run(python_repo, output, True, 40, 120, scoped)


def test_legacy_click_checkpoint_keeps_original_scope(tmp_path, monkeypatch):
    repo = factory.ROOT / ".work/click"
    if not repo.exists():
        pytest.skip("Public baseline checkout not available")
    monkeypatch.setattr(generation, "ROOT", tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-config"))
    profile = factory.repository_profile(repo)
    output = tmp_path / "output"
    run = generation.start_run(repo, output, False, 40, 120, profile)
    del run["state"]["repository_profile"]
    factory.write_json(run["private"] / "state.json", run["state"])
    scoped = factory.repository_profile(repo, "src/click/types.py")
    with pytest.raises(click.ClickException, match="scope changed"):
        generation.start_run(repo, output, True, 40, 120, scoped)
    assert generation.start_run(repo, output, True, 40, 120, profile)["state"]["calls"] == 0


@pytest.mark.parametrize("configuration,contents", [
    ("pytest.toml", '[pytest]\ntestpaths = ["./checks"]\n'),
    ("pytest.ini", '[pytest]\ntestpaths = ./checks\n'),
    ("setup.cfg", '[tool:pytest]\ntestpaths = ignored-because-pyproject-wins\n'),
])
def test_test_configuration_precedence_and_flat_package(python_repo, configuration, contents):
    (python_repo / "src/example").rename(python_repo / "example")
    (python_repo / configuration).write_text(contents)
    factory.run(["git", "add", "."], cwd=python_repo)
    factory.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "Flat layout"], cwd=python_repo)
    profile = factory.repository_profile(python_repo)
    assert profile["test_path"] == "checks" and profile["pythonpath"] == "/app"
    assert profile["source_files"] == ["example/__init__.py", "example/numbers.py"]
    assert "example/numbers.py:double" in generation.source_index(python_repo, profile)[0]


def test_failing_baseline_never_starts_model(python_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(generation, "ROOT", tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-config"))
    def failure(*args, **kwargs):
        raise click.ClickException("Baseline failed")
    monkeypatch.setattr(factory, "check_baseline", failure)
    monkeypatch.setattr(generation, "ask", lambda *args: pytest.fail("Model called before baseline passed"))
    with pytest.raises(click.ClickException, match="Baseline failed"):
        generation.generate_tasks(python_repo, tmp_path / "output", False, 40, 120)


def test_structured_response_checkpoint_and_environment(tmp_path, monkeypatch):
    run = fake_run_state(tmp_path)
    commands = []
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    class Process:
        returncode = 0
        def __init__(self, command, **kwargs):
            assert "GEMINI_API_KEY" not in kwargs["env"]
            assert "shell_tool" in command and "--ephemeral" in command
            commands.append(command)
            self.command, self.log = command, kwargs["stdout"]
        def communicate(self, prompt, timeout):
            assert "not-a-real-key" not in prompt
            Path(self.command[self.command.index("-o") + 1]).write_text('{"value":"ok"}')
            self.log.write('{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":2}}\n')
    monkeypatch.setattr(generation.subprocess, "Popen", Process)
    schema = generation.object_schema({"value": generation.TEXT})
    assert generation.ask(run, "stage", "prompt", schema) == {"value": "ok"}
    assert generation.ask(run, "stage", "prompt", schema) == {"value": "ok"}
    assert len(commands) == 1
    assert run["state"]["calls_metadata"][0]["usage"]["input_tokens"] == 10
    generation.ask(run, "stage", "changed prompt", schema)
    assert len(commands) == 2
    assert commands[0][commands[0].index("-c") + 1] == 'model_reasoning_effort="medium"'
    generation.ask(run, "candidate/review-0", "review", schema)
    assert commands[-1][commands[-1].index("-c") + 1] == 'model_reasoning_effort="high"'


@pytest.mark.parametrize("failure", [None, 400, 401, 403, 429, 500, 302, "timeout", "network", "incomplete", "refusal", "malformed", "schema"])
def test_direct_api_without_cli_and_without_secret_persistence(tmp_path, monkeypatch, failure):
    run = fake_run_state(tmp_path)
    run["state"]["backend"] = "openai"
    run["api_key"] = "sk-test-do-not-persist"
    requests = []
    monkeypatch.setattr(generation.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Codex CLI was invoked"))
    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.openai.com" and 0 < timeout <= 480
        def request(self, method, path, body, headers):
            assert (method, path) == ("POST", "/v1/responses")
            assert headers["Authorization"] == "Bearer " + run["api_key"]
            assert run["api_key"] not in body.decode()
            payload = json.loads(body)
            assert payload["store"] is False and payload["max_output_tokens"] == 12000
            assert payload["text"]["format"]["strict"] is True
            assert "tools" not in payload and "previous_response_id" not in payload
            requests.append(payload)
            if failure == "timeout":
                raise TimeoutError(run["api_key"])
            if failure == "network":
                raise OSError(run["api_key"])
        def getresponse(self):
            return self
        @property
        def status(self):
            return failure if isinstance(failure, int) else 200
        def read(self, limit):
            if failure == "malformed":
                return b"not json"
            content = [{"type": "output_text", "text": '{"value":"ok"}' if failure != "schema" else '{"wrong":true}'}]
            if failure == "refusal":
                content = [{"type": "refusal", "refusal": "Declined"}]
            return json.dumps({"status": "incomplete" if failure == "incomplete" else "completed",
                "model": "resolved-test-model", "output": [{"type": "message", "content": content}],
                "usage": {"input_tokens": 100, "output_tokens": 20,
                          "input_tokens_details": {"cached_tokens": 30},
                          "output_tokens_details": {"reasoning_tokens": 5}}}).encode()
        def close(self):
            pass
    monkeypatch.setattr(generation.http.client, "HTTPSConnection", Connection)
    schema = generation.object_schema({"value": generation.TEXT})
    if failure:
        with pytest.raises(click.ClickException) as error:
            generation.ask(run, "stage", "prompt", schema)
        assert run["api_key"] not in str(error.value)
        assert not list(run["private"].rglob("response.json"))
        assert run["state"]["calls"] == 1 and len(requests) == 1
    else:
        assert generation.ask(run, "stage", "prompt", schema) == {"value": "ok"}
        assert generation.ask(run, "stage", "prompt", schema) == {"value": "ok"}
        assert len(requests) == 1
        generation.ask(run, "candidate/review-0", "review", schema)
        assert [r["reasoning"]["effort"] for r in requests] == ["medium", "high"]
        metadata = run["state"]["calls_metadata"][0]
        assert metadata["response_model"] == "resolved-test-model"
        assert metadata["usage"] == {"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 30, "reasoning_output_tokens": 5}
    assert all(run["api_key"] not in p.read_text() for p in run["private"].rglob("*") if p.is_file())


def test_api_run_ignores_codex_config_and_requires_same_backend_on_resume(python_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(generation, "ROOT", tmp_path)
    config = tmp_path / "codex/config.toml"
    config.parent.mkdir()
    config.write_text("invalid TOML: must not be read in API mode")
    monkeypatch.setenv("CODEX_HOME", str(config.parent))
    profile = factory.repository_profile(python_repo)
    output = tmp_path / "output"
    run = generation.start_run(python_repo, output, False, 40, 120, profile, "openai", "test-model", "sk-test-only")
    assert run["state"]["model"] == "test-model" and run["state"]["backend"] == "openai"
    assert "sk-test-only" not in (run["private"] / "state.json").read_text()
    assert generation.start_run(python_repo, output, True, 40, 120, profile, "openai", "test-model", "sk-new-key")["state"]["calls"] == 0
    with pytest.raises(click.ClickException, match="changed"):
        generation.start_run(python_repo, output, True, 40, 120, profile, "openai", "different-model", "sk-new-key")
    config.write_text('model = "test-model"\n')
    with pytest.raises(click.ClickException, match="Backend"):
        generation.start_run(python_repo, output, True, 40, 120, profile, "codex", "test-model")


@pytest.mark.parametrize("stdin", [False, True])
def test_cli_api_key_is_removed_from_environment_before_pipeline(tmp_path, monkeypatch, stdin):
    calls = []
    key = "sk-test-private-value"
    monkeypatch.setenv("OPENAI_API_KEY", key)
    def generate(*args):
        assert "OPENAI_API_KEY" not in generation.os.environ
        assert args[-3:] == ("openai", "test-model", key)
        calls.append(args)
    monkeypatch.setattr(generation, "generate_tasks", generate)
    arguments = ["generate", "--repo", str(tmp_path), "--backend", "openai", "--model", "test-model"]
    if stdin:
        arguments.append("--api-key-stdin")
    result = CliRunner().invoke(factory.cli, arguments, input=key + "\n" if stdin else None)
    assert result.exit_code == 0, result.output
    assert len(calls) == 1 and key not in result.output


def test_api_configuration_fails_before_running_pipeline(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(generation, "generate_tasks", lambda *args: pytest.fail("Pipeline started without API settings"))
    arguments = ["generate", "--repo", str(tmp_path), "--backend", "openai"]
    assert CliRunner().invoke(factory.cli, arguments).exit_code != 0
    assert CliRunner().invoke(factory.cli, arguments + ["--model", "test-model"]).exit_code != 0


def test_call_budget_stops_before_starting_model(tmp_path):
    run = fake_run_state(tmp_path)
    run["state"]["calls"] = run["max_calls"]
    with pytest.raises(click.ClickException, match="budget reached"):
        generation.ask(run, "stage", "prompt", generation.REVIEW)


def test_expired_time_budget_does_not_start_container(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A process was started after the deadline")
    monkeypatch.setattr(factory.subprocess, "run", unexpected)
    with pytest.raises(click.ClickException, match="time budget reached"):
        factory.run(["docker", "run"], log=tmp_path / "run.log", deadline=time.time() - 1)


@pytest.mark.parametrize("answer", ['not JSON', '{"unexpected":true}'])
def test_malformed_response_is_not_a_completed_checkpoint(tmp_path, monkeypatch, answer):
    run = fake_run_state(tmp_path)
    class Process:
        returncode = 0
        def __init__(self, command, **kwargs):
            self.command = command
        def communicate(self, prompt, timeout):
            Path(self.command[self.command.index("-o") + 1]).write_text(answer)
    monkeypatch.setattr(generation.subprocess, "Popen", Process)
    with pytest.raises(click.ClickException, match="Invalid structured response"):
        generation.ask(run, "stage", "prompt", generation.REVIEW)
    assert run["state"]["calls"] == 1
    assert not list(run["private"].rglob("response.json"))


def test_interrupted_model_stage_can_be_resumed(tmp_path, monkeypatch):
    run = fake_run_state(tmp_path)
    signals = []
    class Process:
        pid = 123
        returncode = 0
        interrupt = True
        def __init__(self, command, **kwargs):
            self.command = command
        def communicate(self, prompt, timeout):
            if self.interrupt:
                raise subprocess.TimeoutExpired(self.command, timeout)
            Path(self.command[self.command.index("-o") + 1]).write_text('{"value":"ok"}')
        def wait(self, timeout=None):
            return 0
    monkeypatch.setattr(generation.subprocess, "Popen", Process)
    monkeypatch.setattr(generation.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    schema = generation.object_schema({"value": generation.TEXT})
    with pytest.raises(click.ClickException, match="interrupted"):
        generation.ask(run, "stage", "prompt", schema)
    assert signals and not list(run["private"].rglob("response.json"))
    Process.interrupt = False
    assert generation.ask(run, "stage", "prompt", schema) == {"value": "ok"}
    assert run["state"]["calls"] == 2


def test_context_rejects_unknown_symbols(tmp_path):
    repo = factory.ROOT / ".work/click"
    if not repo.exists():
        pytest.skip("Public baseline checkout not available")
    with pytest.raises(click.ClickException, match="Unknown"):
        generation.source_context({"repo": repo}, {"target_symbols": ["../credentials:Secret"]})


def test_rejected_candidates_are_never_exported(tmp_path, monkeypatch):
    run = fake_run_state(tmp_path)
    run["state"].update(started_at=time.time(), base_commit=factory.BASE_COMMIT,
                         accepted={}, rejected={}, reasoning_policy={"generation":"medium","review":"high"})
    monkeypatch.setattr(factory, "check_repository", lambda *args: None)
    monkeypatch.setattr(generation, "repository_profile", lambda *args: run["profile"])
    monkeypatch.setattr(generation, "source_index", lambda *args: ({}, "index"))
    monkeypatch.setattr(factory, "check_baseline", lambda *args, **kwargs: None)
    monkeypatch.setattr(generation, "start_run", lambda *args: run)
    monkeypatch.setattr(generation, "plan_tasks", lambda run: {"tasks":[
        {"id":f"candidate-{i}","title":f"Candidate {i}"} for i in range(7)]})
    monkeypatch.setattr(generation, "generate_tests", lambda *args: {"tests":""})
    monkeypatch.setattr(generation, "generate_solution", lambda *args: {"edits":[]})
    monkeypatch.setattr(generation, "check_candidate", lambda *args: (
        tmp_path / "rejected", tmp_path / "evidence", {"valid":False,"mutation_caught":False}))
    monkeypatch.setattr(generation, "ask", lambda *args: {
        "approved":False,"repair_target":"reject","reason":"Feature contradicts its specification","issues":[]})
    with pytest.raises(click.ClickException, match="Only 0/5"):
        generation.generate_tasks(tmp_path, run["output"], False, 40, 120)
    assert len(run["state"]["rejected"]) == 7
    assert not (run["output"] / "tasks").exists()


def test_exported_samples_require_new_generation_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(generation, "ROOT", tmp_path)
    output = tmp_path / "output"
    (output / "tasks/sample").mkdir(parents=True)
    with pytest.raises(click.ClickException, match="new output directory"):
        generation.start_run(tmp_path, output, True, 40, 120)


def test_completed_run_resumes_after_budget_without_model_calls(tmp_path, monkeypatch):
    run = fake_run_state(tmp_path)
    run["deadline"] = time.time() - 1
    run["state"]["accepted"] = {}
    for i in range(5):
        name = f"task-{i}"
        directory = run["output"] / "tasks" / name
        directory.mkdir(parents=True)
        (directory / "instruction.md").write_text(f"Feature {i}")
        run["state"]["accepted"][name] = generation.package_digest(directory)
    monkeypatch.setattr(factory, "check_repository", lambda *args: None)
    monkeypatch.setattr(generation, "repository_profile", lambda *args: run["profile"])
    monkeypatch.setattr(generation, "source_index", lambda *args: ({}, "index"))
    monkeypatch.setattr(generation, "start_run", lambda *args: run)
    monkeypatch.setattr(factory, "check_baseline", lambda *args, **kwargs: pytest.fail("Repeated completed stage"))
    generation.generate_tasks(tmp_path, run["output"], True, 40, 120)
    assert run["state"]["calls"] == 0
    (directory / "instruction.md").write_text("Changed")
    with pytest.raises(click.ClickException, match="changed"):
        generation.generate_tasks(tmp_path, run["output"], True, 40, 120)


def test_ui_uses_saved_reports_and_does_not_accept_partial_tasks(tmp_path):
    import ui
    task = tmp_path / "tasks/example-task"
    factory.write_json(tmp_path / "generation-plan.json", {"tasks": [
        {"id": "example-task", "title": "Example", "instruction": "Frozen requirement"}]})
    factory.write_json(task / "validation.json", {"accepted": True, "nop": report("failure"), "oracle": report("passed")})
    assert ui.task_data(tmp_path)["tasks"][0]["status"] == "in-progress"
    factory.write_json(task / "mutation.json", {"caught": True, "report": report("failure")})
    factory.write_json(task / "review.json", {"approved": True})
    data = ui.task_data(tmp_path, detail="example-task")
    assert data["status"] == "accepted" and data["feature_cases"] == 1
    assert data["instruction"] == "Frozen requirement"
    assert data["validation"]["nop"]["feature"]["cases"][0]["status"] == "failure"


@pytest.mark.parametrize("resume,existing", [(False, False), (False, True), (True, True)])
def test_ui_start_invokes_generator_once_and_rejects_foreign_requests(tmp_path, monkeypatch, resume, existing):
    import http.client
    import threading
    import ui
    commands, release = [], threading.Event()
    class Process:
        def __init__(self, command, **kwargs):
            commands.append(command)
            self.stdout = iter(["Baseline passed.\n"])
        def wait(self, timeout=None):
            release.wait(3)
            return 0
        def poll(self):
            return 0 if release.is_set() else None
    monkeypatch.setattr(ui.subprocess, "Popen", Process)
    if existing:
        (tmp_path / "fresh/tasks/saved-task").mkdir(parents=True)
    server, stop = ui.make_server(tmp_path, tmp_path / "fresh", 0, "src/example")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", port)
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        status, data = response.status, response.read()
        connection.close()
        return status, json.loads(data)
    try:
        body = json.dumps({"resume": resume})
        headers = {"Origin": f"http://127.0.0.1:{port}", "X-Factory-UI": "1"}
        assert request("POST", "/api/start", body)[0] == 403
        assert not commands
        assert request("POST", "/api/start", '{"resume":"yes"}', headers)[0] == 400
        assert request("POST", "/api/start", body, headers)[0] == 202
        assert request("POST", "/api/start", body, headers)[0] == 409
        assert len(commands) == 1 and ("--resume" in commands[0]) == resume
        assert commands[0][commands[0].index("--scope") + 1] == "src/example"
        destination = Path(commands[0][commands[0].index("--output") + 1])
        assert destination.parent == tmp_path
        assert (destination == tmp_path / "fresh") == (resume or not existing)
        if existing:
            assert (tmp_path / "fresh/tasks/saved-task").is_dir()
        assert request("GET", "/api/task?id=../../auth.json")[0] == 400
        assert request("GET", "/api/task?id=unknown-task")[0] == 404
        assert request("GET", "/api/state", headers={"Host": "foreign.example"})[0] == 403
        status, state = request("GET", "/api/state")
        assert status == 200 and state["running"]
    finally:
        release.set()
        server.shutdown()
        stop()
        thread.join(3)


def test_ui_api_key_uses_stdin_and_never_appears_in_state(tmp_path, monkeypatch):
    import http.client
    import threading
    import ui
    key = "sk-ui-test-private"
    commands, inputs, release, started = [], [], threading.Event(), threading.Event()
    class Input(io.StringIO):
        def close(self):
            inputs.append(self.getvalue())
            super().close()
    class Process:
        def __init__(self, command, **kwargs):
            assert key not in str(command) and "OPENAI_API_KEY" not in kwargs["env"]
            commands.append(command)
            self.stdin = Input()
            self.stdout = iter(["OpenAI propose (call 1/40)...\n", key + "\n"])
        def wait(self, timeout=None):
            started.set()
            release.wait(3)
            return 0
        def poll(self):
            return 0 if release.is_set() else None
    monkeypatch.setattr(ui.subprocess, "Popen", Process)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-parent-must-not-leak")
    server, stop = ui.make_server(tmp_path, tmp_path / "output", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", port)
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        status, data = response.status, response.read().decode()
        connection.close()
        return status, data
    headers = {"Origin": f"http://127.0.0.1:{port}", "X-Factory-UI": "1"}
    try:
        body = {"resume": False, "backend": "openai", "model": "test-model", "api_key": key}
        assert request("POST", "/api/start", json.dumps(body))[0] == 403
        assert request("POST", "/api/start", json.dumps({**body, "api_key": ""}), headers)[0] == 400
        assert request("POST", "/api/start", json.dumps({**body, "model": key}), headers)[0] == 400
        assert request("POST", "/api/start", json.dumps(body), headers)[0] == 202
        assert started.wait(2)
        assert inputs == [key + "\n"]
        assert commands[0][commands[0].index("--backend") + 1] == "openai"
        assert "--api-key-stdin" in commands[0]
        _, state = request("GET", "/api/state")
        assert key not in state and "[redacted]" in state
        assert all(key not in p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    finally:
        release.set()
        server.shutdown()
        stop()
        thread.join(3)


def test_live_artifact_tree_and_previews_stay_inside_generated_files(tmp_path, monkeypatch):
    import threading
    from urllib.error import HTTPError
    from urllib.request import urlopen
    import ui
    monkeypatch.setattr(ui, "ROOT", tmp_path)
    output = tmp_path / "output"
    private = tmp_path / ".work/runs" / generation.digest(str(output.resolve()))[:16]
    server, stop = ui.make_server(tmp_path, output, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def get(path):
        with urlopen(f"http://127.0.0.1:{server.server_port}" + path) as response:
            return json.load(response)
    try:
        assert get("/api/state")["tree"] == []
        task = output / "tasks/example-task"
        task.mkdir(parents=True)
        file = task / "instruction.md"
        file.write_text("First requirement <script>not executable</script>")
        nodes = get("/api/state")["tree"]
        assert any(n["path"] == "output/tasks/example-task" and n["kind"] == "folder" for n in nodes)
        url = "/api/file?path=output/tasks/example-task/instruction.md"
        assert get(url)["content"] == file.read_text()
        file.write_text("Updated requirement")
        assert get(url)["content"] == "Updated requirement"
        assert get("/api/state")["tree"] != nodes
        outside = tmp_path / "private.md"
        outside.write_text("private content")
        (task / "solution.patch").symlink_to(outside)
        (output / "evidence").symlink_to(tmp_path, target_is_directory=True)
        (output / "auth.json").write_text('{"private":true}')
        factory.write_json(output / "harbor/raw/report.json", {"raw": True})
        draft = private / "candidates/example-task-r0"
        draft.mkdir(parents=True)
        (draft / "instruction.md").write_text("Candidate requirement")
        (private / "prompt.txt").write_text("Private model prompt")
        tree = get("/api/state")["tree"]
        paths = {n["path"] for n in tree}
        assert "candidates/example-task-r0/instruction.md" in paths
        assert get("/api/file?path=candidates/example-task-r0/instruction.md")["content"] == "Candidate requirement"
        for path in ("output/auth.json", "output/harbor/raw/report.json", "output/tasks/example-task/solution.patch",
                     "output/tasks/example-task", "../private.md", "candidates/../prompt.txt"):
            assert path not in {n["path"] for n in tree if n["kind"] == "file"}
            with pytest.raises(HTTPError) as error:
                get("/api/file?path=" + path)
            assert error.value.code == 404
        file.unlink()
        assert "output/tasks/example-task/instruction.md" not in {n["path"] for n in get("/api/state")["tree"]}
        with pytest.raises(HTTPError):
            get(url)
    finally:
        server.shutdown()
        stop()
        thread.join(3)
