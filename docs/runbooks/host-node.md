# Multi-platform execution nodes

One host can advertise **Android, iOS and Browser** together. These are system capabilities reported from configured adapters, not free-form labels users need to maintain. Case `device_platform` is the routing source; no duplicate platform tag is required. Node capabilities do not prove that a resource is ready: scheduling also requires a fresh observation, a ready engine, matching case constraints, and an available exclusive lease. A locked iPhone or unavailable browser cannot substitute for an Android device.

## Start a unified host runtime

1. Update the control plane and node packages. Apply all migrations through `0020` if not already applied. This change adds no database migration. See the [browser guide](browser-node.md) and [iOS guide](ios-node.md) for engine/driver prerequisites.
2. Copy `config/host-node.env.example` to a local ignored environment file. Set `NODE_ID`, `NODE_STATE_DIR`, `API_URL`, and `ARTEMIS_URL`.
3. Set `NODE_ANDROID_SERIALS` to explicitly enrolled Android serials, comma separated. Set `NODE_IOS_SERIAL` to the enrolled iPhone UDID. Set `ARTEMIS_BROWSER_SLOTS` and `ARTEMIS_BROWSER_HEADED_SLOTS` identically on the host supervisor and engine. Leave a platform's resource variables empty to disable it. Serial identifiers must be unique across all platforms on a host.
4. For iOS, configure the same `IOS_UDID`, `IOS_SESSION_FILE`, Appium endpoint and MJPEG endpoint on the engine and host. The current adapter supports **one iPhone/Appium/WDA endpoint per unified host runtime**. Signing and real-device acceptance remain required. Multiple Android devices and browser slots are supported.
5. Load the environment and run `uv run python -m node_agent.supervisor.host` from Kraken. For remote input, configure `ARTEMIS_ROOT` and `ARTEMIS_PYTHON` as in the existing mobile-node setup. Each remote action routes to its resource platform and retains the engine's shared device lock; Android and iOS do not switch a process-global platform during operation.

All adapters share one central runtime generation, pending-event/evidence spool and runtime lock. Do **not** start independent Android, iOS and browser supervisors using the same node ID: separate runtime owners fence one another. The older single-platform entry points remain available for nodes that only run one adapter.

To consolidate existing nodes, first stop assigning new work, let active attempts finish or reconcile them, and wait for pending events/evidence to be acknowledged. Stop old supervisors before changing ownership. Use a new empty state directory for the unified runtime after draining; do not overwrite an existing device-bound spool's identity or discard pending evidence. Existing iPhone ownership is exclusive across node IDs and must not be changed by blind re-registration. Reusing the existing iPhone node ID avoids that ownership change. Changing browser mode while its lease is held remains prohibited.

## Scheduling and UI

The node page shows readable platform badges and a platform filter. Device/resource readiness and occupancy remain visible separately. Disabled platforms are removed from the host advertisement and their resources become unavailable; their active leases/history are retained for recovery. Legacy inventory reports merge platform capabilities instead of overwriting other platforms. Simulated nodes remain separate from real execution nodes.

For mobile tasks, select **移动设备（按用例平台自动分配）**. Android and iOS cases may coexist in that task: the scheduler matches each case's Stable platform to a node, then selects a ready, free device matching the case constraints. The specific-device option remains available. Existing saved tasks retain their previous execution mode; selecting automatic assignment makes a task real execution, not simulation.

Browser tasks retain their entry URL, browser engine, viewport and independent capacity settings. Browser and mobile cases remain separate tasks because their execution configurations differ, but those tasks may share the same host concurrently. The single `headless` case tag still controls browser mode: tagged cases allow either mode; untagged cases require headed instances. No media capability taxonomy is introduced.

The control plane continues to own leases, state, command admission and retries. A platform badge alone never bypasses resource readiness, remote-control exclusion, or a task's concurrency/order limit. Unmatched automatic mobile cases stay queued with a platform-specific reason.
