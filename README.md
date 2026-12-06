# Coding Task Factory

## Submission materials

Public source: https://github.com/abhcr/coding-task-factory

UI demo: https://drive.google.com/file/d/15VX1XvUt4Ig8PJj2BdQFOrMEfLzW1JgG/view

The repository includes the source files and `innodata-task-factory-submission.zip`, a complete reviewed snapshot with the five task packages, validation evidence, presentation and UI video. For the supplied samples and recorded UI replay, extract the archive and work inside its `coding-task-factory/` folder. Fresh generation can also run from the source files at the repository root. No credentials or private Git history are included.


Python + Click prototype for the Innodata AI Hackathon, targeting feature-development tasks in `pallets/click`.

The deliverable is a reusable generator. It creates fresh requirements, tests and reference implementations through Codex; there is no hard-coded task catalogue. Sample packages are outputs of the tool. The actual accepted count and call evidence are recorded in `output/run.json` after each completed candidate.

The supplied batch contains **five accepted tasks and 103 feature cases**. All five achieved Harbor nop 0.0 / oracle 1.0, detected one behavioural mutation each, and passed another complete replay without model credentials in containers with only loopback networking. See `output/validation-summary.csv`, `output/validation-summary.json` and `output/submission/SUBMISSION.txt`. `output/evidence/` records generation checks; `output/revalidation/` records the final packages' strict-isolation replay. The factory's 29 checks also pass, including UI launch and request-boundary coverage.

## Requirements

- Python 3.12 or later, Git, Docker with Compose and Buildx.
- A running Docker engine.
- Python dependencies pinned in `requirements.txt`, including Harbor 0.25.0.
- Codex CLI on `PATH`, signed in with your own account, for **generation only**. Existing task packages can be validated without Codex or model credentials.

The development run used `codex-cli 0.171.0-alpha.13.2` from the Codex desktop installation. Generation uses that CLI's ephemeral sessions, structured-output schemas, read-only sandbox and tool-disable flags; your CLI must support those options. The factory does not install Codex or bundle an account.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
git clone --branch 8.5.1 --depth 1 https://github.com/pallets/click.git .work/click
.venv/bin/python factory.py baseline --repo .work/click
.venv/bin/python factory.py generate --repo .work/click --output fresh-output
```

The baseline must be the unmodified Click release commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. Each task starts independently from that commit. The container image is pinned by digest, and the upstream source is fetched by the full commit hash.

On the development Mac, the isolated Colima instance can be used with:

```sh
export DOCKER_HOST="unix://$HOME/.colima/innodata/docker.sock"
export DOCKER_CONFIG="$PWD/.work/docker"
```

Those two environment settings are specific to this machine. Standard Docker installations can use their existing configuration.

## Visual interface

```sh
.venv/bin/python factory.py serve --repo .work/click --output ui-output
```

Open `http://127.0.0.1:8765` and choose **Start generation**. The button launches the same bounded CLI pipeline, using the repository and output directory specified when starting the server. Only one run can be active. Starting another fresh batch creates a dated sibling output directory so existing packages are preserved. Enable **Resume checkpoint** to reuse completed, unchanged stages after interruption.

The output file tree refreshes every 1.2 seconds, highlights new or changed files, and includes temporary candidate packages alongside exported artifacts. Only files are clickable; folders remain labels. Clicking a file opens a text popup that also refreshes when the file changes. Model prompts, raw execution directories, credentials, and symlinks are excluded. File previews are limited to the first 2 MB, with truncation clearly labelled.

The interface follows actual generator messages, animates the active stage, and lists candidate and accepted tasks. Task details show frozen requirements, generated tests, the reference patch, review/repair reasons, and individual baseline, solution, and mutation test outcomes. Progress reflects accepted task counts; it does not estimate model completion percentages. Stop the local server with Ctrl+C to interrupt its active generation process.

**Recorded run** inspects the supplied sample evidence. **Replay pipeline** animates its actual captured CLI events with waits condensed and is explicitly labelled as recorded. It makes no model calls. Saved final reports remain labelled as such during playback.

The UI uses Python's standard-library HTTP server and a single HTML file, with no additional dependencies. It listens only on loopback; the browser receives no model credentials or raw Codex logs. The model configuration and execution limits remain unchanged.

## Structured generation

1. Verify the unchanged baseline in Docker.
2. Build a compact Python AST index of relevant public Click APIs. Codex proposes five distinct feature candidates and two reserves, selecting exact source symbols.
3. Supply only those source excerpts to a separate requirements-review session. Freeze the reviewed specifications before writing code.
4. Generate tests and reference edits in separate sessions. Initial authors do not see each other's output; repairs receive reviewed failure evidence. Python checks the structured JSON and constructs patches; Codex never edits the baseline.
5. Run Harbor nop and oracle in fresh containers, then check a deliberately incorrect behavioural mutation.
6. Review requirements, tests, edits and evidence together. Repair only against the frozen specification, with at most two repair cycles per candidate. A test change requires an explicit reason that it contradicted the specification.
7. Export only accepted packages, reviewed verifier evidence, and generation metadata.

The model has no repository-browsing tools. The AST index and selected excerpts bound its input; generation runs sequentially. The configured model is retained, with **medium reasoning for generation and high reasoning for reviews**, as selected for this submission. The original configuration, per-call settings, elapsed time and reported token usage are retained. This reduces unnecessary context; it does not claim a measured optimal token count.

Defaults are five accepted tasks, seven candidates, two repair cycles each, 40 Codex calls, eight minutes per call and two hours overall. `--max-calls` and `--max-minutes` may lower these limits. The time budget starts with the first run and includes interruptions. An incomplete run exits unsuccessfully and reports the completed count.

Resume with the same repository and output directory:

```sh
.venv/bin/python factory.py generate --repo .work/click --output fresh-output --resume
```

Completed model stages are reused only for matching input hashes. Accepted packages are checked for changes. An interrupted or malformed response is never treated as a completed stage. Private prompts, responses and raw execution logs live under `.work/runs/`; do not include that directory in the submission. Review `output/run.json`, task `generation.json`, and task `review.json` for provenance and repair decisions.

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

Authentication stays in Codex's existing storage. The factory does not read authentication files, copy tokens, or pass API-key environment variables to Codex. No authentication storage is mounted into test containers. Builds download pinned upstream source and dependencies. Each task explicitly sets Docker Compose `network_mode: none`; the verifier checks that only the loopback interface exists before running tests and saves `isolation.json`. Generated source is executed only inside those containers.

There is no hosted endpoint or API key to submit. Reviewers run the source locally, validate the saved packages without model credentials, or sign in to their own Codex CLI to generate a new batch. Do not commit `.work/`, `.venv/`, raw Harbor job directories or personal environment files.

## Factory checks

```sh
.venv/bin/python -m pytest -q test_factory.py
```

These exercise acceptance/rejection, missing reports, collection failures, untrusted edit paths and anchors, malformed model responses, interruption/resumption, unchanged-stage reuse, call budgets and credential-environment exclusion.
Default pytest discovery is limited to the factory checks. Generated feature tests run through Harbor inside their task containers.

## Upstream test scope

The factory uses Click's standard `pytest tests` configuration. Click 8.5.1 excludes its 31,000 stress-test cases by default. They are not claimed as executed. On the baseline development run, 2,434 tests passed, 24 were skipped, and one was an expected failure. The container includes `less`, which is required by Click's existing pager tests. No upstream code or tests were modified to make the baseline pass.

## Sources and disclosure

- [Official participant guide](https://docs.google.com/document/d/1dk_C057AJFQsL5UzmNZ1YoQB7AWSml7go0NUrX-UrCM/edit)
- [Click 8.5.1 source](https://github.com/pallets/click/tree/cf19179e8e2fd54c601378cec9e0d21bb12b6fb1)
- [Harbor task format](https://docs.harborframework.com/tasks/overview)

Click is licensed under BSD-3-Clause; its license remains in the cloned source and container. Codex assisted with the factory implementation. Model generation details and any manual interventions are disclosed with the submission outputs. The model identity records the CLI's selected model; a separately resolved backend model identifier is not exposed by this CLI's JSON events.
