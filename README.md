# Coding Task Factory

## Submission materials

Public source: https://github.com/abhcr/coding-task-factory

UI demo: https://drive.google.com/file/d/15VX1XvUt4Ig8PJj2BdQFOrMEfLzW1JgG/view

The repository root contains the current source, including the 7 December 2026 update for direct API-key generation and bounded Python repository discovery. `innodata-task-factory-submission.zip` preserves the original submitted source, five task packages, validation evidence, presentation and UI video. To inspect those samples with the updated UI, extract the ZIP into a separate directory and copy only its `coding-task-factory/output/` folder beside the current root `factory.py`. Run the current root source for API-key generation; the archived source uses the original Codex CLI workflow. No credentials or private Git history are included.


Python + Click prototype for the Innodata AI Hackathon. The submitted sample targets `pallets/click`; the current source also discovers compatible Python/pytest repositories.

The deliverable is a reusable generator. It creates fresh requirements, tests and reference implementations through the OpenAI API or Codex CLI; there is no hard-coded task catalogue. Sample packages are outputs of the tool. The actual accepted count and call evidence are recorded in `output/run.json` after each completed candidate.

The supplied batch contains **five accepted tasks and 103 feature cases**. All five achieved Harbor nop 0.0 / oracle 1.0, detected one behavioural mutation each, and passed another complete replay without model credentials in containers with only loopback networking. See `output/validation-summary.csv`, `output/validation-summary.json` and `output/submission/SUBMISSION.txt`. `output/evidence/` records generation checks; `output/revalidation/` records the final packages' strict-isolation replay. The current factory has 62 passing checks, including direct API success/failure handling, credential boundaries, repository discovery, scope-aware resumption and UI launch. The submitted archive retains its original source and evidence.

## Requirements

- Python 3.12 or later, Git, Docker with Compose and Buildx.
- A running Docker engine.
- Python dependencies pinned in `requirements.txt`, including Harbor 0.25.0.
- For fresh generation: an OpenAI API key with access to the chosen model, **or** an authenticated Codex CLI. The OpenAI API mode requires no Codex installation, login, or configuration. Saved task validation requires neither.

The original submission used `codex-cli 0.171.0-alpha.13.2`. Only the optional `codex` backend requires that CLI's ephemeral sessions, structured-output schemas, read-only sandbox and tool-disable flags. The direct API backend uses Python's standard-library HTTPS client and the OpenAI Responses API; it adds no package dependencies.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
git clone --branch 8.5.1 --depth 1 https://github.com/pallets/click.git .work/click
.venv/bin/python factory.py baseline --repo .work/click
.venv/bin/python factory.py serve --repo .work/click --output fresh-output
```

Open `http://127.0.0.1:8765`, keep **OpenAI API · no Codex CLI**, choose a model, enter your own API key and select **Start generation**. The dropdown offers GPT-6 Astra (default), GPT-6.2 Astra, GPT-6.2 Sol and GPT-6 Luna. Your API project must have access to the selected model and sufficient quota. API usage is billed to your account. Re-enter the key when resuming; it is not saved by the app.

For terminal generation, provide the key through `OPENAI_API_KEY` in your local environment and run:

```sh
.venv/bin/python factory.py generate --repo .work/click --output fresh-output \
  --backend openai --model gpt-6-astra
```

Alternatively, supply the key over stdin with `--api-key-stdin`. There is no command-line argument that accepts the key itself. `--backend codex` retains the original login-based workflow; it is the CLI default for backward compatibility. In API mode `--model` is required and may name any API model supporting strict JSON-schema responses and medium/high reasoning. The UI provides the four listed choices.

The supplied Click baseline is release commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. Other repositories use their current clean checkout commit. Each task starts independently from its recorded commit. The container image is pinned by digest, and the upstream source is fetched by the full commit hash.

On the development Mac, the isolated Colima instance can be used with:

```sh
export DOCKER_HOST="unix://$HOME/.colima/innodata/docker.sock"
export DOCKER_CONFIG="$PWD/.work/docker"
```

Those two environment settings are specific to this machine. Standard Docker installations can use their existing configuration.

## Other repositories and compatibility

Run discovery before spending model tokens:

```sh
.venv/bin/python factory.py inspect --repo /path/to/checkout
# For larger repositories, choose a source directory or one source file:
.venv/bin/python factory.py inspect --repo /path/to/checkout --scope src/package/component
.venv/bin/python factory.py baseline --repo /path/to/checkout --scope src/package/component --output fresh-output
.venv/bin/python factory.py generate --repo /path/to/checkout --scope src/package/component --output fresh-output --backend openai --model gpt-6-astra
```

`inspect` reads Git's tracked-file inventory, root package/test configuration, and only the bounded source scope. It runs no repository code, containers, or model calls. Its `baseline_verified: false` means discovery alone does not establish runtime compatibility. `generate` verifies the unchanged upstream suite in Docker before calling the model. The full configured regression suite still runs; scope limits source inspection and edits, not regression coverage.

| Criterion | Supported first version |
| --- | --- |
| Checkout | Clean Git checkout with a credential-free public HTTPS origin and a remotely fetchable commit |
| Language/runtime | Python source installable and testable in the pinned Python 3.12 Linux image |
| Packaging | Root `pyproject.toml` declaring `[project].name` and `[build-system].build-backend`; editable pip install |
| Layout | `src/`, root Python packages, or root modules; one selected source scope |
| Test setup | pytest 9.2; one relative test directory with `test_*.py` tests; no existing `test_factory_feature.py` |
| Test dependencies | `test`/`tests` optional extra, or a flat `test`/`tests` dependency group; otherwise pytest only |
| Runtime dependencies | Installable during image build without credentials or custom OS setup; tests run offline, without services or secrets |
| Baseline | Unchanged suite passes; feature/regression suites each fit the existing 240-second verifier limit |
| Feature scope | Small additions to existing selected Python files; no new dependencies, modules, or upstream-test changes |

Discovery follows root pytest configuration precedence for `pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini`, `pyproject.toml`, `tox.ini`, and `setup.cfg`. It does not execute CI workflows or guess custom setup commands. JavaScript/C++, multi-project workspaces, service-dependent tests, custom build systems, and undeclared test dependencies need further adaptation.

Generic source discovery reads at most **24 Python files / 256 KiB**; larger scopes stop with an actionable error. Each configuration file is limited to 64 KiB. The model receives an API index capped at **20,000 characters**, then selected source excerpts capped at **40,000 characters**. Test authors additionally receive at most two conftest excerpts and two test examples, capped at 3,000 characters each. These are character bounds, not measured token guarantees. There are no extra model calls for discovery, and the existing call/time budgets remain in effect. A scoped index cannot prove novelty across code outside that scope.

The detected settings are saved in `repository.json` and each package's `tests/repository.json`. Resume refuses a changed commit or repository profile. `serve` accepts the same `--scope`; the UI uses the detected repository identity and displays discovery progress.

Compatibility verification used ItsDangerous commit `672971d66a2ef9f85151e53283113f33d642dabd`: eight source files, a 7,645-character index, and 297 unchanged upstream tests passing. A manually authored six-case integration fixture passed Harbor nop 0.0 / oracle 1.0 and detected a behavioural mutation while preserving all 297 regressions. This verifies packaging and validation on another repository; it is not a new AI-generated five-task batch. Discovery and these checks used zero model calls. Click's original baseline also retained 2,434 passes, 24 skips, one expected failure and 31,000 default deselections.

## Visual interface

```sh
.venv/bin/python factory.py serve --repo .work/click --output ui-output
```

Open `http://127.0.0.1:8765` and choose **Start generation**. The button launches the same bounded CLI pipeline, using the repository and output directory specified when starting the server. Only one run can be active. Starting another fresh batch creates a dated sibling output directory so existing packages are preserved. Enable **Resume checkpoint** to reuse completed, unchanged stages after interruption.

The output file tree refreshes every 1.2 seconds, highlights new or changed files, and includes temporary candidate packages alongside exported artifacts. Only files are clickable; folders remain labels. Clicking a file opens a text popup that also refreshes when the file changes. Model prompts, raw execution directories, credentials, and symlinks are excluded. File previews are limited to the first 2 MB, with truncation clearly labelled.

The interface follows actual generator messages, animates the active stage, and lists candidate and accepted tasks. Task details show frozen requirements, generated tests, the reference patch, review/repair reasons, and individual baseline, solution, and mutation test outcomes. Progress reflects accepted task counts; it does not estimate model completion percentages. Stop the local server with Ctrl+C to interrupt its active generation process.

**Recorded run** inspects the supplied sample evidence. **Replay pipeline** animates its actual captured CLI events with waits condensed and is explicitly labelled as recorded. It makes no model calls. Saved final reports remain labelled as such during playback.

The UI uses Python's standard-library HTTP server and a single HTML file, with no additional dependencies. It listens only on loopback. In API mode the password field sends the entered key to this local server, which passes it to the Python generator over stdin. The server never returns the key in status responses; it is not put in URLs, process arguments, browser storage, checkpoints, or task artifacts. The field clears after the start request. Codex login credentials and raw execution logs are not exposed to the browser.

## Structured generation

1. Verify the unchanged baseline in Docker.
2. Build a compact Python AST index of the selected public APIs. The model proposes five distinct feature candidates and two reserves, selecting exact source symbols.
3. Supply only those source excerpts to a separate requirements-review session. Freeze the reviewed specifications before writing code.
4. Generate tests and reference edits in separate sessions or independent API requests. Initial authors do not see each other's output; repairs receive reviewed failure evidence. Python checks the structured JSON and constructs patches; the model never edits the baseline.
5. Run Harbor nop and oracle in fresh containers, then check a deliberately incorrect behavioural mutation.
6. Review requirements, tests, edits and evidence together. Repair only against the frozen specification, with at most two repair cycles per candidate. A test change requires an explicit reason that it contradicted the specification.
7. Export only accepted packages, reviewed verifier evidence, and generation metadata.

The model has no repository-browsing tools. The AST index and selected excerpts bound its input; generation runs sequentially. The configured model is retained, with **medium reasoning for generation and high reasoning for reviews**, as selected for this submission. The original configuration, per-call settings, elapsed time and reported token usage are retained. This reduces unnecessary context; it does not claim a measured optimal token count.

Defaults are five accepted tasks, seven candidates, two repair cycles each, 40 model calls, an eight-minute call/request timeout and two hours overall. API requests also cap output at 12,000 tokens, including reasoning, and make no automatic retries. Refusals, incomplete outputs, schema failures, authentication errors and quota errors stop the stage without a successful checkpoint. Usage is recorded when returned by the API; interrupted calls may still incur charges and their usage may be unknown. `--max-calls` and `--max-minutes` may lower the run limits. The time budget starts with the first run and includes interruptions. An incomplete run exits unsuccessfully and reports the completed count.

Resume with the same repository and output directory:

```sh
.venv/bin/python factory.py generate --repo .work/click --output fresh-output --resume --backend openai --model gpt-6-astra
```

Completed model stages are reused only for matching input hashes, backend, model and repository settings. Accepted packages are checked for changes. An interrupted or malformed response is never treated as a completed stage. Private prompts, responses and execution metadata live under `.work/runs/`; do not include that directory in the submission. Review `output/run.json`, task `generation.json`, and task `review.json` for provenance and repair decisions.

The supplied sample batch lives in `output/`; generate into a new directory such as `fresh-output/`. A completed local five-task run can be resumed without another model call. Exported samples intentionally omit private checkpoints and cannot be resumed as the original local generation run.

## Validation

```sh
.venv/bin/python factory.py validate path/to/task --evidence output/harbor
```

Each task contains requirements, a reference patch, feature tests, a Dockerfile, and Harbor metadata. The verifier runs the unchanged upstream regression suite and the generated feature tests separately, inside a container with runtime network access disabled.

A task is accepted only when:

- Harbor `nop`: every generated feature test fails, while upstream regression results remain valid.
- Harbor `oracle`: the reference patch makes every generated feature test pass.
- The same feature tests are collected in both runs, with no skips or collection errors.
- The upstream tests have identical pass/skip outcomes before and after the patch.

Passing task packages include `tests/fail_to_pass.json`, `tests/pass_to_pass.json`, and `validation.json`. Harbor stores full execution logs and JUnit XML under the evidence directory. A failed run is not counted as an accepted task.

The generator also requires a behavioural mutation to fail at least one feature assertion while preserving regression outcomes and the test inventory. Its evidence is in `mutation.json`. The `validate` command also replays a saved mutation when present, in a fresh container, without Codex or model credentials. Copy a saved package before revalidating if you want to preserve its original report timestamps and generation checkpoint hash.

## Authentication and execution

API mode uses a key held in process memory and sends it only in the Authorization header to `https://api.openai.com/v1/responses`. The endpoint is fixed and redirects are not followed. It does not read Codex configuration or credentials. `OPENAI_API_KEY` is removed from the generator's environment before Git, Docker or Harbor subprocesses start. Requests have no tools or shared conversation history, use strict JSON-schema output and set `store: false` (this is not a promise of zero provider retention). Model response identity and returned token usage are recorded; request headers and API error bodies are not logged.

Codex mode keeps authentication in Codex's existing storage; the factory does not read its authentication files or pass API-key environment variables to it. No model credentials are mounted or injected into test containers. Builds download pinned upstream source and dependencies. Each task explicitly sets Docker Compose `network_mode: none`; the verifier checks that only the loopback interface exists before running tests and saves `isolation.json`. Generated source is executed only inside those containers.

There is no hosted prototype endpoint or shared account. Reviewers run the source locally and supply their own API key for fresh generation, or select the optional Codex backend. Saved packages remain independently verifiable without model credentials. Do not commit `.work/`, `.venv/`, raw Harbor job directories or personal environment files.

API integration verification covers successful structured responses with Codex execution blocked, resume isolation, usage reporting, malformed/refused/incomplete responses, HTTP errors, timeouts, environment removal and UI stdin transport with secret-leak checks. A real request with a deliberately invalid key returned the expected 401 without saving the key. A successful paid API generation run has not yet been performed.

## Factory checks

```sh
.venv/bin/python -m pytest -q test_factory.py
```

These exercise acceptance/rejection, missing reports, collection failures, untrusted edit paths and anchors, malformed model responses, interruption/resumption, unchanged-stage reuse, call budgets, credential-environment exclusion, bounded repository discovery, configuration precedence, scope changes and baseline failure before model calls.
Default pytest discovery is limited to the factory checks. Generated feature tests run through Harbor inside their task containers.

## Upstream test scope

The factory uses Click's standard `pytest tests` configuration. Click 8.5.1 excludes its 31,000 stress-test cases by default. They are not claimed as executed. On the baseline development run, 2,434 tests passed, 24 were skipped, and one was an expected failure. The container includes `less`, which is required by Click's existing pager tests. No upstream code or tests were modified to make the baseline pass.

## Sources and disclosure

- [Official participant guide](https://docs.google.com/document/d/1dk_C057AJFQsL5UzmNZ1YoQB7AWSml7go0NUrX-UrCM/edit)
- [Click 8.5.1 source](https://github.com/pallets/click/tree/cf19179e8e2fd54c601378cec9e0d21bb12b6fb1)
- [Harbor task format](https://docs.harborframework.com/tasks/overview)

Click is licensed under BSD-3-Clause; its license remains in the cloned source and container. Codex assisted with the factory implementation. Model generation details and any manual interventions are disclosed with the submission outputs. Codex runs record the CLI's selected model; API runs additionally record the model identifier returned by the Responses API.
