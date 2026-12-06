import copy
import json
from pathlib import Path
import subprocess
import time

import click
import pytest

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
def test_untrusted_patch_paths_and_ambiguous_anchors(tmp_path, path, old):
    repo = tmp_path / "repo"
    (repo / "src/click").mkdir(parents=True)
    (repo / "src/click/a.py").write_text("x = 'x'\n")
    spec = {"id": "example-task", "title": "Example", "instruction": "Example"}
    with pytest.raises(click.ClickException):
        factory.package_task(repo, tmp_path / "package", spec, "def test_feature(): pass\n",
                             [{"path": path, "old": old, "new": "y"}])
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
            "state": {"model": "test-model", "effort": "medium", "calls": 0, "calls_metadata": []}}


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
    monkeypatch.setattr(factory, "check_repository", lambda repo: None)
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
    monkeypatch.setattr(factory, "check_repository", lambda repo: None)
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
    server, stop = ui.make_server(tmp_path, tmp_path / "fresh", 0)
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
