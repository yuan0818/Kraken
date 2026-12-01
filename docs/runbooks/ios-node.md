# iOS on a macOS node

For Android, iOS and Browser on the same node ID, use the [unified host runtime](host-node.md). Single-platform supervisors must not share a node ID.

This adapter connects Kraken to an explicitly configured iPhone through Appium XCUITest / WebDriverAgent (WDA). The control plane remains the source of truth for tasks, leases, command history, and evidence. Android ADB/scrcpy remains unchanged.

## Current scope

- A dedicated macOS node ID and one configured iPhone UDID per node runtime.
- Separate iOS readiness, model, system version, capability and failure-reason fields. USB presence alone never means ready. Appium confirms UDID before use.
- Screenshots and WDA XML hierarchy; demand-driven MJPEG browser preview with latest-frame backpressure. This is not H.264/MSE and not a stored execution recording.
- Tap, long press, swipe, swipe with endpoint hold, Unicode text, Home and volume keys. Coordinates use the captured viewport identity and Appium logical points. Old orientation coordinates are rejected.
- Terminal-style `device info`, `screen capture`, `app launch <bundle-id>`, `app terminate <bundle-id>` with existing server-side command history. iOS has no Android shell, Back or recent-apps key; use gestures or UI buttons.
- iOS OS cases and iOS App cases. Case platform is versioned with content and enforced during device scheduling and start authorization. Existing cases default to Android.
- Execution engine iOS driver, platform initialization, action dispatch, step screenshot/hierarchy evidence, and existing report pipeline. Continuous single-finger drags are supported; multi-touch and Bezier gestures are explicitly unsupported.

Not included: IPA installation/provisioning, automatic signing, stored iOS video/audio recordings, crash-log collection, Android ANR checks on iOS, or automatic trust/developer-mode changes. App launch commands require explicit bundle IDs. Quality tools that require Android recording are not exposed on iOS.

## Installation and configuration

1. Install full Xcode compatible with the phone's iOS version. Complete first launch / license setup. On the phone, trust this Mac and enable Developer Mode and UI Automation. The operator supplies WDA development signing/provisioning; no private key or password belongs in Git. A paid developer membership is not inherently required: an Apple Account Personal Team can be tried for local development, subject to WDA/Xcode compatibility. Apple states that free provisioning profiles expire after seven days and require rebuild/reinstallation; this needs maintenance for unattended runs. USB trust and basic device identification do not themselves require development signing. See [Apple membership comparison](https://developer.apple.com/support/compare-memberships/).
2. Install Appium with the XCUITest driver following its official device setup documentation. Bind Appium to loopback; the control plane never exposes Appium directly. Start it with `appium --address 127.0.0.1 --port 4723`.
3. In Kraken, synchronize the Python workspace (`uv sync --all-packages`). Install the shared transport into the separate execution-engine virtual environment as well:

   ```sh
   uv pip install --python ../artemis/.venv/bin/python -e ./packages/ios-device
   ```

   The execution engine must include the accompanying iOS driver changes. `/api/run/defaults` advertises `ios_driver_version: 1`. An older engine leaves the device unavailable for task scheduling.
4. Copy `config/ios-node.env.example` to a local ignored file. Replace the UDID and absolute session path; resolve engine paths from your chosen launch directory. Export the same `IOS_UDID`, `IOS_APPIUM_URL`, and `IOS_SESSION_FILE` to the node and execution engine. Use a separate node ID / state directory from Android.
5. Optionally point `IOS_CAPABILITIES_FILE` at a local JSON object with Appium XCUITest signing and port options. The node pins the UDID and protective reset settings. App install / launch options are rejected in this persistent shared session. For multiple Appium installations, use distinct WDA and MJPEG ports. The MJPEG endpoint must be forwarded to this same device by Appium; an arbitrary `mjpegScreenshotUrl` does not create the USB forward.
6. Run `.venv/bin/python scripts/ios_preflight.py` for read-only checks. Before a session exists, WDA reports not ready. The script does not sign, install or create sessions.
7. Start the engine with its existing console command and the shared iOS environment, then start the node:

   ```sh
   .venv/bin/python -m node_agent.supervisor.artemis --platform ios --serial "$IOS_UDID"
   ```

8. The node creates/reuses the Appium session and publishes readiness. Open the device's remote-control page. A phone can be automation-ready for remote control while its execution engine is unavailable; scheduling additionally requires a ready compatible engine and a free lease.

## Ownership and recovery

The node owns session creation. The execution engine and input worker attach using a local mode-0600 session descriptor. The descriptor is transport identity, not a second task database. Input uses the existing engine cross-process device lock in addition to the central remote/task lease.

A failed mutation is never automatically retried. A reply timeout has an unknown outcome. Touch actions attempt release in `finally`. A session is recreated only after Appium explicitly reports `invalid session id`; a timeout, mismatched UDID, or corrupt descriptor cannot trigger a second session. A `.creating` marker also prevents blind retry after a session-creation timeout; inspect Appium before manually removing that marker. Node restart retains the session to permit reconciliation, and active/uncertain tasks prevent session recreation. Confirm a lost session is stopped before manually repairing its descriptor. Releasing remote control releases the lease, not WDA. Disconnects and locked devices stop scheduling.

Read-only screenshot/preview sessions may coexist with execution. Preview is not evidence of a passed case: the execution engine still captures and uploads its own step evidence. An absent iOS diagnostic report means not collected, never “no crash”.

## Verification without signing

No device signing is required for the deterministic tests:

```sh
.venv/bin/pytest tests/contracts/test_ios_device.py -q
pnpm --filter @kraken/web test
pnpm build
```

Database tests use `TEST_DATABASE_URL` and isolated, temporary schemas (never run migrations on a live control-plane DB for verification):

```sh
TEST_DATABASE_URL=postgresql+psycopg://... .venv/bin/pytest tests/integration/test_ios.py -q
```

In the execution engine, run `tests/unit/test_ios_driver.py`; install the shared package first. Its Appium transport, device state and model initialization are simulated. The tests cover UDID binding, logical/pixel conversion, stale coordinates, Unicode input, pointer release, interrupted sessions, remote ownership/history, platform scheduling and MCP screenshot evidence. These checks do not prove iPhone compatibility, WDA signing, USB forwarding, gesture timing or actual model verdicts. Hardware acceptance remains pending until Xcode/signing is available.

References: [XCUITest device setup](https://appium.github.io/appium-xcuitest-driver/latest/getting-started/device-setup/), [capabilities](https://appium.github.io/appium-xcuitest-driver/latest/reference/capabilities/), [mobile commands](https://appium.github.io/appium-xcuitest-driver/latest/reference/execute-methods/).


## Verification record (2026-11-26)

- Kraken backend suite excluding live-stack tests: 159 passed, using a dedicated verification database and temporary schemas. The iOS test additionally follows prepare → ready → execute admission → started → cancel and checks platform preservation in each command.
- Execution-engine targeted regression: 158 passed, 1 existing skip. Tests use mock model configuration and simulated iOS transport; no model-provider API call or physical-device mutation is required.
- Frontend: TypeScript / production build passed; 5 packet/playback unit tests passed.
- Playwright browser checks with all API and video traffic mocked: MJPEG canvas rendering, control lease UI, right-hand terminal and command history, swipe with a 660 ms endpoint hold and viewport identity, and the dedicated iOS case-editor page with Android-only fields absent. Browser console had no errors during the remote-control check.
- Host read-only preflight correctly reports not ready: full Xcode, Appium, configured UDID and signed WDA session are not present. No hardware acceptance is claimed and no signing or device installation was attempted.
