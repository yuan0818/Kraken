from uuid import uuid4

import pytest
from control_plane.entrypoints.api import app
from control_plane.infrastructure import db
from control_plane.modules import catalogs, service, tasks
from fastapi.testclient import TestClient
from node_agent.spool import Spool
from node_agent.transport.client import RuntimeClient
from platform_contracts.models import BrowserExecution, Command
from platform_contracts.tasks import CreateTask, SaveTask, TaskConfiguration
from pydantic import ValidationError


def inventory(client, **overrides):
    body = dict(
        node_id="web-node", slots=["browser-1", "browser-2"], engines=["chromium"], ready=True
    )
    return client.post("/api/nodes/browser-inventory", json={**body, **overrides})


def task(conn, engines=None, count=3, tags=None):
    cases = []
    for i in range(count):
        case = service.create_case(conn, f"Browser case {i}")
        content = dict(
            schema_version=3,
            app_id=str(catalogs.UNSORTED_APP),
            title="Web",
            purpose="Submit form",
            device_platform="browser",
            steps=["Fill username and submit"],
            assertions=["Welcome is visible"],
            browser_engines=engines or [],
            required_tags=tags[i] if tags is not None else ["headless"],
        )
        version = service.add_version(conn, case["id"], content)
        service.set_stable(conn, case["id"], version["id"])
        cases.append(case["id"])
    item = tasks.create(conn, CreateTask(name="Web task", request_id=uuid4()), "anonymous")
    item = tasks.save(
        conn,
        item["id"],
        SaveTask(
            expected_revision=1,
            name="Web task",
            case_ids=cases,
            configuration=TaskConfiguration(
                browser=BrowserExecution(url="http://127.0.0.1:8099/"),
                max_retries=1,
                retry_interval_seconds=0,
            ),
        ),
        "anonymous",
    )
    return item


def dispatch(conn):
    db.execute(conn, "UPDATE commands SET dispatch_ready=true")


@pytest.mark.parametrize("headless", [True, False])
def test_browser_capacity_freezing_admission_and_report(database, tmp_path, headless):
    client = TestClient(app)

    def observe(**overrides):
        return inventory(
            client, headed_slots=[] if headless else ["browser-1", "browser-2"], **overrides
        )

    assert observe().status_code == 200
    assert client.post("/api/nodes/register", json={"node_id": "web-node"}).status_code == 409
    with database.begin() as conn:
        item = task(conn, engines=["chromium"])
        batch = tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert service.schedule_one(conn)
        assert service.schedule_one(conn)
        assert not service.schedule_one(conn)  # Two slots, three cases.
        assert db.one(conn, "SELECT count(*) n FROM leases WHERE released_at IS NULL")["n"] == 2
        dispatch(conn)
    runtime = RuntimeClient(client, "web-node", Spool(tmp_path, "web-node"))
    jobs = runtime.refresh()
    observe()  # Re-advertise readiness after central runtime recovery.
    prepare = Command.model_validate(jobs[0]["command"])
    assert prepare.device_platform == "browser" and not prepare.simulation
    runtime.claim(prepare)
    runtime.spool.event(prepare, "ready")
    observe(ready=False, engines=[])  # Recovery heartbeat must retain applicability.
    runtime.refresh()
    observe()
    with database.begin() as conn:
        dispatch(conn)
    job = next(j for j in runtime.refresh() if str(j["attempt_id"]) == str(prepare.attempt_id))
    execute = Command.model_validate(job["command"])
    assert execute.kind == "execute" and execute.content.device_platform == "browser"
    assert execute.browser.headless is headless
    assert prepare.browser.headless is headless
    assert execute.browser.url == "http://127.0.0.1:8099/"
    assert runtime.claim(execute)["start"] is True
    assert runtime.claim(execute)["start"] is False  # Never double launch.
    runtime.spool.event(execute, "started")
    runtime.refresh()
    report = client.put(
        f"/api/nodes/web-node/execution-reports/{execute.command_id}",
        json={
            "session_status": "completed",
            "browser_diagnostics": ["console: fixture warning"],
            "steps": [{"number": 1, "action": "点击 提交", "validation": "passed"}],
        },
    )
    assert report.status_code == 204, report.text
    runtime.spool.event(
        execute,
        "finished",
        verdict="fail",
        cleanup="verified",
        evidence="complete",
        reason="Expected text absent",
    )
    runtime.refresh()
    with database.begin() as conn:
        row = db.one(
            conn,
            "SELECT payload FROM execution_reports WHERE attempt_id=:id",
            id=execute.attempt_id,
        )
        assert row["payload"]["browser_diagnostics"]
        assert service.schedule_one(conn)  # Freed slot is reusable.
        assert tasks.batch(conn, batch["id"])


def test_browser_mismatch_stale_inventory_and_slot_retirement(database):
    client = TestClient(app)
    inventory(client, engines=["firefox"])
    with database.begin() as conn:
        item = task(conn, engines=["chromium"], count=1)
        tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert not service.schedule_one(conn)
    inventory(client)
    with database.begin() as conn:
        db.execute(conn, "UPDATE devices SET observed_at=now()-interval '1 minute'")
        assert not service.schedule_one(conn)
    inventory(client, slots=["browser-1"], busy_slots=["browser-1"])
    with database.begin() as conn:
        assert not service.schedule_one(conn)
        assert (
            db.one(conn, "SELECT artemis_state FROM devices WHERE serial='browser-2'")[
                "artemis_state"
            ]
            == "unavailable"
        )
    inventory(client, slots=["browser-1"])
    with database.begin() as conn:
        assert service.schedule_one(conn)


def test_browser_configuration_and_task_platform_validation():
    for url in ["file:///etc/hosts", "javascript:alert(1)", "https://user:password@example.com"]:
        with pytest.raises(ValidationError):
            BrowserExecution(url=url)
    browser = BrowserExecution(url="http://intranet/")
    with pytest.raises(ValidationError):
        TaskConfiguration(browser=browser, target_device_id=uuid4())
    with pytest.raises(ValidationError):
        TaskConfiguration(browser=browser, quality_tools=["audio"])
    assert tasks.preflight(
        {
            "configuration": {"browser": browser.model_dump()},
            "cases": [{"code": "a", "stable_ready": True, "stable_platform": "android"}],
        }
    )


def test_browser_inventory_preserves_user_tags_and_replaces_engine_capabilities(database):
    client = TestClient(app)
    inventory(client)
    with database.begin() as conn:
        db.execute(conn, "UPDATE devices SET tags=tags || '[\"environment:qa\"]'::jsonb")
    inventory(client, engines=["firefox"])
    with database.begin() as conn:
        tags = db.one(conn, "SELECT tags FROM devices ORDER BY serial LIMIT 1")["tags"]
        assert "environment:qa" in tags and "browser_engine:firefox" in tags
        assert "browser_engine:chromium" not in tags


def test_mixed_modes_queue_reason_and_leased_mode_is_immutable(database):
    client = TestClient(app)
    assert inventory(client, headed_slots=["browser-2"]).status_code == 200
    with database.begin() as conn:
        item = task(conn, tags=[[], ["headless"], []])
        tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert service.schedule_one(conn)
        assert service.schedule_one(conn)
        assert not service.schedule_one(conn)
        assigned = db.rows(conn, "SELECT payload FROM commands ORDER BY created_at")
        assert assigned[0]["payload"]["browser"]["headless"] is False
        assert assigned[1]["payload"]["browser"]["headless"] is True
        waiting = db.one(conn, "SELECT reason FROM attempts WHERE state='queued'")
        assert "有界面" in waiting["reason"]
    # Neither heartbeat nor a configuration change may switch an active lease's mode.
    assert inventory(client, headed_slots=[]).status_code == 409
    assert inventory(client, headed_slots=["browser-2"]).status_code == 200


def test_untagged_case_waits_on_headless_only_node_then_dispatches_headed(database):
    client = TestClient(app)
    inventory(client)
    with database.begin() as conn:
        item = task(conn, count=1, tags=[[]])
        tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert not service.schedule_one(conn)
        assert "有界面" in db.one(conn, "SELECT reason FROM attempts")["reason"]
    inventory(client, headed_slots=["browser-1"])
    with database.begin() as conn:
        assert service.schedule_one(conn)
        assert db.one(conn, "SELECT reason FROM attempts")["reason"] == ""
        assert (
            db.one(conn, "SELECT payload FROM commands")["payload"]["browser"]["headless"] is False
        )


def test_stable_removing_headless_permission_cancels_preparation(database, tmp_path):
    client = TestClient(app)
    inventory(client)
    with database.begin() as conn:
        item = task(conn, count=1)
        tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert service.schedule_one(conn)
        dispatch(conn)
    runtime = RuntimeClient(client, "web-node", Spool(tmp_path, "web-node"))
    prepare = Command.model_validate(runtime.refresh()[0]["command"])
    with database.begin() as conn:
        case = db.one(
            conn,
            "SELECT c.id,v.content FROM cases c JOIN case_versions v ON v.id=c.stable_version_id",
        )
        content = {**case["content"], "required_tags": []}
        version = service.add_version(conn, case["id"], content)
        service.set_stable(conn, case["id"], version["id"])
    runtime.claim(prepare)
    runtime.spool.event(prepare, "ready")
    runtime.refresh()
    with database.begin() as conn:
        assert db.one(conn, "SELECT state FROM attempts")["state"] == "cancel_pending"
        assert (
            db.one(conn, "SELECT count(*) n FROM commands WHERE payload->>'kind'='execute'")["n"]
            == 0
        )


def test_headless_is_permission_not_required_resource_tag():
    tagged = {"device_platform": "browser", "required_tags": ["headless"]}
    untagged = {"device_platform": "browser"}
    assert service.matches_device(tagged, [], "browser", True)
    assert service.matches_device(tagged, [], "browser", False)
    assert not service.matches_device(untagged, ["headless"], "browser", True)
    assert service.matches_device(untagged, [], "browser", False)
    assert not service.matches_device(untagged, [], "browser", None)
    assert not service.matches_device({"required_tags": ["headless"]}, [], "android")


def test_unavailable_headed_slot_does_not_disable_headless_capacity(database):
    client = TestClient(app)
    inventory(client, headed_slots=["browser-2"], unavailable_slots=["browser-2"])
    with database.begin() as conn:
        item = task(conn, count=2, tags=[[], ["headless"]])
        tasks.trigger(conn, item["id"], uuid4(), item["revision"], "anonymous")
        assert service.schedule_one(conn)
        assert not service.schedule_one(conn)
        assert db.one(conn, "SELECT payload FROM commands")["payload"]["serial"] == "browser-1"
