"""Local UI for the existing generator; no model access occurs in the browser."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

import click

from factory import ROOT, BASE_COMMIT
from generation import digest


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        # Reports may be observed while the generator is writing them.
        return {} if default is None else default


def task_data(output, private=None, detail=None):
    state = read_json(private / "state.json") if private else read_json(output / "run.json")
    plan = read_json(output / "generation-plan.json").get("tasks", [])
    specs = {s["id"]: s for s in plan}
    tasks = []
    ids = list(dict.fromkeys([*specs, *(p.name for p in sorted((output / "tasks").glob("*")) if p.is_dir())]))
    for task_id in ids:
        if detail and task_id != detail:
            continue
        path = output / "tasks" / task_id
        exported = path.is_dir()
        if not exported and private:
            attempts = sorted((private / "candidates").glob(f"{task_id}-r*"))
            if attempts:
                path = attempts[-1]
        generation = read_json(path / "generation.json")
        spec = generation.get("specification", specs.get(task_id, {}))
        validation = read_json(path / "validation.json")
        mutation = read_json(path / "mutation.json")
        review = read_json(path / "review.json")
        rejected = state.get("rejected", {}).get(task_id)
        accepted = exported and validation.get("accepted") is True and mutation.get("caught") is True and review.get("approved") is True
        task = {"id": task_id, "title": spec.get("title", task_id),
                "category": spec.get("category", "feature"),
                "status": "accepted" if accepted else "rejected" if rejected else "in-progress" if path.is_dir() else "queued",
                "feature_cases": len(validation.get("oracle", {}).get("feature", {}).get("cases", [])),
                "nop": validation.get("nop", {}).get("reward"),
                "oracle": validation.get("oracle", {}).get("reward"),
                "mutation": mutation.get("caught"), "reason": (rejected or {}).get("reason", "")}
        if detail:
            task.update(instruction=spec.get("instruction", ""), validation=validation, mutation_report=mutation,
                        review=review, repairs=generation.get("repairs", []), targets=spec.get("target_symbols", []))
            for key, relative in (("tests", "tests/test_feature.py"), ("patch", "solution/solution.patch")):
                file = path / relative
                task[key] = file.read_text() if file.is_file() else "Not generated yet."
            return task
        tasks.append(task)
    profile = state.get("repository_profile") or read_json(output / "repository.json")
    return {"tasks": tasks, "calls": state.get("calls", 0), "model": state.get("model"),
            "backend": state.get("backend", "codex"),
            "reasoning_policy": state.get("reasoning_policy", {}),
            "repository_name": profile.get("name", "click" if state.get("base_commit") == BASE_COMMIT else ""),
            "base_commit": state.get("base_commit", profile.get("base_commit"))}


def artifact_tree(output, private=None):
    roots = {"output": output}
    if private:
        roots["candidates"] = private / "candidates"
    names = {
        "generation-plan.json", "run.json", "repository.json", "validation-summary.json", "validation-summary.csv",
        "Dockerfile", "docker-compose.yaml", "baseline.log", "baseline.xml", "provenance.json",
        "instruction.md", "task.toml", "solution.patch", "solve.sh", "test_feature.py", "test.sh",
        "verify.py", "fail_to_pass.json", "pass_to_pass.json", "validation.json", "mutation.json",
        "review.json", "generation.json", "report.json", "reward.txt", "feature.log", "regression.log",
        "feature.xml", "regression.xml", "isolation.json", "harbor-result.json", "environment.json",
    }
    nodes, files = [], {}
    for scope, root in roots.items():
        if not root.is_dir():
            continue
        for directory, folders, filenames in os.walk(root):
            relative = os.path.relpath(directory, root)
            prefix = scope if relative == "." else scope + "/" + relative
            folders[:] = sorted(name for name in folders if not name.startswith(".")
                                and not os.path.islink(os.path.join(directory, name))
                                and (scope != "output" or relative != "." or name in {
                                    "baseline", "tasks", "evidence", "revalidation"}))
            if scope == "output" and relative == ".":
                folders.sort(key=("baseline", "tasks", "evidence", "revalidation").index)
            nodes.append({"path": prefix, "kind": "folder",
                          "name": root.name if relative == "." else os.path.basename(directory)})
            for name in sorted(filenames):
                path = root / name if relative == "." else root / relative / name
                if name not in names or path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                key = prefix + "/" + name
                nodes.append({"path": key, "name": name, "kind": "file",
                              "size": stat.st_size, "modified": str(stat.st_mtime_ns)})
                files[key] = path
    return nodes, files


def make_server(repo, output, port, scope=None):
    configured_output = output
    private = ROOT / ".work/runs" / digest(str(output.resolve()))[:16]
    state = {"running": False, "exit_code": None, "started_at": None, "events": []}
    lock = threading.Lock()
    process = None

    def execute(resume, backend, model, api_key):
        nonlocal process
        command = [sys.executable, "-u", str(ROOT / "factory.py"), "generate",
                   "--repo", str(repo), "--output", str(output)]
        if resume:
            command.append("--resume")
        if scope:
            command += ["--scope", scope]
        command += ["--backend", backend]
        if model:
            command += ["--model", model]
        if backend == "openai":
            command.append("--api-key-stdin")
        state["events"].append({"recorded_at": time.time(), "text": "$ factory.py generate" + (" --resume" if resume else "")})
        try:
            process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.PIPE if backend == "openai" else subprocess.DEVNULL,
                                       env={key: value for key, value in os.environ.items() if key != "OPENAI_API_KEY"},
                                       text=True, start_new_session=True, bufsize=1)
            if backend == "openai":
                process.stdin.write(api_key + "\n")
                process.stdin.close()
            for line in process.stdout:
                line = line.rstrip().replace(str(ROOT), ".")
                if api_key:
                    line = line.replace(api_key, "[redacted]")
                if "private diagnostic:" in line:
                    line = line.split("private diagnostic:")[0] + "private diagnostic retained locally."
                state["events"].append({"recorded_at": time.time(), "text": line})
            state["exit_code"] = process.wait()
        except OSError as error:
            state["events"].append({"recorded_at": time.time(), "text": f"Error: {error}"})
            state["exit_code"] = 1
        finally:
            state["running"] = False

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body, content_type="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def local_request(self):
            expected = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host") == expected

        def do_GET(self):
            if not self.local_request():
                self.respond(403, {"error": "Use the local URL printed by the server."})
                return
            url = urlsplit(self.path)
            if url.path == "/":
                self.respond(200, (ROOT / "ui.html").read_text(), "text/html")
            elif url.path == "/api/state":
                self.respond(200, {**state, **task_data(output, private), "repo": str(repo),
                                   "output": str(output), "can_resume": (private / "state.json").exists(),
                                   "tree": artifact_tree(output, private)[0]})
            elif url.path == "/api/recorded":
                transcript = ROOT / "output/submission/demo-transcript.jsonl"
                events = [json.loads(line) for line in transcript.read_text().splitlines()] if transcript.exists() else []
                self.respond(200, {**task_data(ROOT / "output"), "events": events,
                                   "tree": artifact_tree(ROOT / "output")[0]})
            elif url.path == "/api/file":
                query = parse_qs(url.query)
                recorded = query.get("mode") == ["recorded"]
                nodes, files = artifact_tree(ROOT / "output" if recorded else output, None if recorded else private)
                key = query.get("path", [""])[0]
                path = files.get(key)
                if path is None:
                    self.respond(404, {"error": "File is not an available generated artifact."})
                    return
                try:
                    with path.open("rb") as stream:
                        data = stream.read(2_000_001)
                except FileNotFoundError:
                    self.respond(404, {"error": "File changed or was removed; waiting for the next refresh."})
                    return
                self.respond(200, {"path": key, "content": data[:2_000_000].decode("utf-8", errors="replace"),
                                   "truncated": len(data) > 2_000_000,
                                   **next(node for node in nodes if node["path"] == key)})
            elif url.path == "/api/task":
                query = parse_qs(url.query)
                task_id = query.get("id", [""])[0]
                if not re.fullmatch(r"[a-z][a-z0-9-]{2,60}", task_id):
                    self.respond(400, {"error": "Invalid task ID."})
                    return
                recorded = query.get("mode") == ["recorded"]
                task = task_data(ROOT / "output" if recorded else output, None if recorded else private, task_id)
                self.respond(200 if task and "id" in task else 404, task if "id" in task else {"error": "Task not found."})
            else:
                self.respond(404, {"error": "Not found."})

        def do_POST(self):
            nonlocal output, private
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if not self.local_request() or self.headers.get("Origin") != origin or self.headers.get("X-Factory-UI") != "1":
                self.respond(403, {"error": "Generation can only be started from the local UI."})
                return
            if self.path != "/api/start":
                self.respond(404, {"error": "Not found."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError()
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or set(body) - {"resume", "backend", "model", "api_key"} or type(body.get("resume")) is not bool:
                    raise ValueError()
                backend, model, api_key = body.get("backend", "codex"), body.get("model", ""), body.get("api_key", "")
                if backend not in ("codex", "openai") or not isinstance(model, str) or not isinstance(api_key, str):
                    raise ValueError()
                model, api_key = model.strip(), api_key.strip()
                if model and (not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", model) or model.startswith("sk-")):
                    raise ValueError()
                if backend == "openai" and (not model or not re.fullmatch(r"[!-~]{1,4096}", api_key)):
                    raise ValueError()
                if backend == "codex" and api_key:
                    raise ValueError()
            except ValueError:
                self.respond(400, {"error": "Choose a generation mode. OpenAI API mode requires a model ID and API key; resume must be a boolean."})
                return
            with lock:
                if state["running"]:
                    self.respond(409, {"error": "A generation run is already active."})
                    return
                if not body["resume"] and ((private / "state.json").exists() or any((output / "tasks").glob("*"))):
                    output = configured_output.with_name(configured_output.name + "-" + time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1000000:06d}")
                    private = ROOT / ".work/runs" / digest(str(output.resolve()))[:16]
                state.update(running=True, exit_code=None, started_at=time.time(), events=[])
                threading.Thread(target=execute, args=(body["resume"], backend, model, api_key), daemon=True).start()
            self.respond(202, {"started": True})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    def stop():
        if process and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        server.server_close()
    return server, stop


def serve_ui(repo, output, port, scope=None):
    server, stop = make_server(repo, output, port, scope)
    click.echo(f"Coding Task Factory: http://127.0.0.1:{server.server_port}")
    click.echo(f"Generation output: {output}. Open the UI and choose Start generation.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop()
