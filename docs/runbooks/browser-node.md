# Browser execution

For Android, iOS and Browser on the same node ID, use the [unified host runtime](host-node.md). Single-platform supervisors must not share a node ID.

Kraken schedules browser cases through independent browser slots. The execution engine uses Playwright; each attempt owns a new browser process and BrowserContext. There is no persistent browser profile, shared cookie store or node SQLite database. Account/server-side data remains shared unless the case prepares independent test data.

## Install and start

1. Update **both** Kraken and the execution engine. Apply control-plane migrations through `0020` (`uv run alembic upgrade head` from Kraken). Back up an existing database before migration.
2. In the engine repository, run `uv sync --group dev` and `uv run playwright install chromium`. Linux hosts also need browser system dependencies: `uv run playwright install --with-deps chromium`. The lockfile pins the tested Playwright line; install browsers using that same environment. Install `firefox` / `webkit` only when those task targets are needed.
3. Copy `config/browser-node.env.example` to a local ignored environment file. Set `API_URL`, `ARTEMIS_URL`, `NODE_ID`, `NODE_STATE_DIR` and the slot list. Start the engine service with the **same `ARTEMIS_BROWSER_SLOTS` and `ARTEMIS_BROWSER_HEADED_SLOTS`**. `ARTEMIS_MAX_CONCURRENT_TASKS` sets an engine-wide concurrency cap when `ARTEMIS_CONCURRENCY_MODE` is unset. Alternatively, `per_device` permits independent slots without that global cap. Task `max_parallel` is a separate control-plane limit. Use distinct node IDs for mobile and browser supervisors even on the same host.
4. With that environment loaded, run from Kraken: `uv run python -m node_agent.supervisor.browser`. The supervisor registers slots, recovers central ownership, then advertises readiness. Missing browser binaries or protocol support prevent scheduling. Restart the engine after installing additional browser binaries.

## Browser modes

Only one case tag is needed: `headless`. Tagged cases may run on either mode, with headless slots preferred to preserve headed capacity. Untagged browser cases require headed slots. Existing cases are not automatically tagged. Other existing resource tags continue to match normally.

`ARTEMIS_BROWSER_HEADED_SLOTS` is a subset of `ARTEMIS_BROWSER_SLOTS`; the remaining slots are headless. An empty subset means all slots are headless. Set both lists identically on the engine and supervisor. Mode mismatches or older engine protocols prevent allocation; the engine also rejects a command whose mode differs from its slot. An occupied slot cannot change mode until its lease is released. Linux headed slots require a desktop session with `DISPLAY`; macOS requires an accessible GUI session. Missing Linux DISPLAY disables only headed slots.

A task can mix tagged and untagged cases. Unmatched cases remain queued with a reason while other eligible cases can use available slots, subject to the task ordering/concurrency settings. At start, the latest Stable tags are checked again; removing headless permission after allocation cancels that preparation instead of launching an unsafe mode. The allocated mode is included in each execution command.

Each slot launches an independent browser process. Headed mode alone does not guarantee codecs, permissions, physical audio/camera routing or isolation between tests sharing host media hardware; those require separate environment validation.

## Configure a task

- Create a case under an application/module, select platform **Browser**, and publish a Stable version. The application may represent a website, mobile application or OS; the case platform chooses execution tools.
- Add browser cases to a test task. Choose **Browser execution (automatic node assignment)**, an HTTP(S) entry URL, engine and viewport. Select the model, concurrency, retries and schedule as for mobile tasks.
- Browser tasks cannot include mobile cases, a phone target or mobile audio/video quality tools. Engine applicability is checked against each case's Stable version. No embedded URL credentials are accepted.
- The batch freezes browser settings and model selection. The actual case Stable content is read at start and preserved as the attempt snapshot. Later edits do not change running attempts.

## Tools and evidence

The planner/operator receives `browser_action` for navigation, semantic click/fill/select/hover/check, keyboard input, accessibility observation, iframe locators, tab selection and native dialog policy. Role/name, label, text, placeholder and test ID are preferred. CSS and screenshot coordinate actions are available when semantic identifiers are insufficient. Ambiguous locators fail rather than selecting the first match. Native dialogs default to dismissal; a case can configure acceptance before triggering one.

Playwright performs element waiting/actionability checks. Mutations are not automatically replayed after a tool timeout; recovery is a separate case attempt governed by the task retry policy. Existing engine assertion/checker tools determine verdicts. A successful click is not a passed assertion.

Reports retain before/after screenshots, semantic operation descriptions, operation markers and per-step validations/assertions through the existing evidence upload pipeline. Console errors, uncaught page errors, failed requests and HTTP error statuses are bounded diagnostics; they do not automatically change the case verdict. Request/response bodies, cookies and headers are not collected. Browser sessions do not generate Android ANR/Crash records.

Current scope does **not** include a browser remote-control terminal, uploaded login-state profiles, arbitrary host file upload/download, Playwright trace archive export or browser recording. Browser screenshots are the primary visual evidence. Chromium has real local fixture verification; Firefox and WebKit use the same driver but require installation and environment-specific acceptance.

## Recovery and isolation

The control plane owns slot leases, command admission, attempt state and retry decisions. Nodes only retain pending events and evidence files until acknowledged. Each launch is fenced by command ID, attempt ID and lease generation. A lost response is reconciled against the original engine session; it is never blindly resubmitted. If a started session cannot be confirmed, the attempt keeps its lease in recovery state. There is no guessed mid-page continuation after a browser process disappears.

Retiring a slot stops new allocation and preserves its active jobs/history. Losing node heartbeats or readiness prevents new allocation. Capacity limits control browser sessions, not backend accounts: concurrent tests modifying the same business entity still need explicit data isolation.
