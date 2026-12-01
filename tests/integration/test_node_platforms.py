from unittest.mock import Mock
from uuid import uuid4

import pytest
from control_plane.entrypoints.api import app
from control_plane.infrastructure import db
from control_plane.modules import catalogs, service, tasks
from fastapi.testclient import TestClient
from node_agent.spool import Spool
from node_agent.supervisor.host import HostSupervisor, resource_config
from node_agent.transport.client import RuntimeClient
from platform_contracts.models import AdbObservation, BrowserExecution, IOSObservation
from platform_contracts.tasks import CreateTask, SaveTask, TaskConfiguration


def advertise(client, node="mixed-host", ios_ready=True):
    assert (
        client.post(
            "/api/nodes/adb-inventory",
            json=dict(node_id=node, serial="ANDROID-001", state="device", artemis_state="ready"),
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/nodes/ios-inventory",
            json=dict(
                node_id=node,
                serial="IOS-000001",
                state="ready" if ios_ready else "locked",
                automation_state="ready",
                artemis_state="ready",
            ),
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/nodes/browser-inventory",
            json=dict(node_id=node, slots=["browser-1"], engines=["chromium"], ready=True),
        ).status_code
        == 200
    )


def task(conn, platforms, **configuration):
    ids = []
    for platform in platforms:
        case = service.create_case(conn, f"{platform} case")
        version = service.add_version(
            conn,
            case["id"],
            dict(
                schema_version=3,
                app_id=str(catalogs.UNSORTED_APP),
                title=platform,
                purpose="Verify platform-specific execution",
                device_platform=platform,
                steps=["Observe screen"],
                assertions=["Screen is visible"],
                required_tags=["headless"] if platform == "browser" else [],
            ),
        )
        service.set_stable(conn, case["id"], version["id"])
        ids.append(case["id"])
    item = tasks.create(conn, CreateTask(name="Platform routing", request_id=uuid4()), "anonymous")
    saved = tasks.save(
        conn,
        item["id"],
        SaveTask(
            expected_revision=1,
            name="Platform routing",
            case_ids=ids,
            configuration=TaskConfiguration(**configuration),
        ),
        "anonymous",
    )
    return tasks.trigger(conn, item["id"], uuid4(), saved["revision"], "anonymous")


def test_host_platform_union_and_simulator_separation(database):
    c = TestClient(app)
    advertise(c)
    advertise(c)  # Repeated inventories must not overwrite another adapter's capability.
    node = c.get("/api/overview").json()["nodes"][0]
    assert set(node["platforms"]) == {"android", "ios", "browser"}
    assert len(node["capabilities"]) == 3
    assert c.post("/api/nodes/register", json={"node_id": "mixed-host"}).status_code == 409
    assert (
        c.post(
            "/api/nodes/adb-inventory",
            json=dict(node_id="mixed-host", serial="browser-1", state="device"),
        ).status_code
        == 409
    )
    assert (
        c.post(
            "/api/nodes/host-inventory", json=dict(node_id="mixed-host", platforms=["android"])
        ).status_code
        == 200
    )
    with database.begin() as conn:
        assert all(
            d["artemis_state"] == "unavailable"
            for d in db.rows(conn, "SELECT artemis_state FROM devices WHERE platform<>'android'")
        )
    assert c.get("/api/overview").json()["nodes"][0]["platforms"] == ["android"]


def test_auto_dispatch_matches_platform_resource_and_readiness(database):
    c = TestClient(app)
    advertise(c, ios_ready=False)
    with database.begin() as conn:
        task(conn, ["ios", "android"], auto_assign=True)
        task(conn, ["browser"], browser=BrowserExecution(url="http://localhost/"))
        assert service.schedule_one(conn)
        assert service.schedule_one(conn)
        assert not service.schedule_one(conn)
        commands = db.rows(conn, "SELECT payload FROM commands")
        assert {v["payload"]["device_platform"] for v in commands} == {"android", "browser"}
        assert all(not v["payload"]["simulation"] for v in commands)
        assert "ios" in db.one(conn, "SELECT reason FROM attempts WHERE state='queued'")["reason"]
    advertise(c)
    with database.begin() as conn:
        assert service.schedule_one(conn)
        assert not service.schedule_one(conn)
        commands = db.rows(conn, "SELECT payload FROM commands")
        assert {v["payload"]["serial"] for v in commands} == {
            "ANDROID-001",
            "IOS-000001",
            "browser-1",
        }
        assert db.one(conn, "SELECT count(*) n FROM leases WHERE released_at IS NULL")["n"] == 3


def test_withdrawn_node_platform_blocks_even_ready_device(database):
    c = TestClient(app)
    advertise(c)
    c.post("/api/nodes/host-inventory", json=dict(node_id="mixed-host", platforms=["browser"]))
    with database.begin() as conn:
        # Even a stale 'ready' resource must not bypass node platform matching.
        db.execute(conn, "UPDATE devices SET artemis_state='ready'")
        task(conn, ["android"], auto_assign=True)
        assert not service.schedule_one(conn)


def test_unified_supervisor_recovers_three_platforms_on_one_runtime(
    database, tmp_path, monkeypatch
):
    import kraken_ios
    import node_agent.devices.ios as ios_module
    import node_agent.supervisor.host as host_module

    monkeypatch.setenv("ARTEMIS_BROWSER_HEADED_SLOTS", "")
    monkeypatch.setattr(kraken_ios, "AppiumDevice", lambda _: Mock())
    monkeypatch.setattr(
        host_module,
        "inspect_device",
        lambda n, s: AdbObservation(node_id=n, serial=s, state="device"),
    )
    monkeypatch.setattr(
        ios_module,
        "observation",
        lambda n, s, *args, **kw: IOSObservation(
            node_id=n, serial=s, state="ready", automation_state="ready"
        ),
    )
    c = TestClient(app)
    native = Mock()
    resources = dict(android=["ANDROID-001"], ios=["IOS-000001"], browser=["browser-1"])
    devices = [
        {"serial": serial, "state": "device", "is_busy": False}
        for serials in resources.values()
        for serial in serials
    ]
    native.get.side_effect = lambda route: (
        {"devices": devices}
        if route == "/api/devices"
        else dict(
            ios_driver_version=1,
            browser_driver_version=2,
            browser_engines=["chromium"],
            browser_slots=["browser-1"],
            browser_headed_slots=[],
        )
    )
    runtime = RuntimeClient(c, "mixed-host", Spool(tmp_path, "mixed-host"))
    host = HostSupervisor(runtime, native, c, "mixed-host", resources)
    try:
        host.cycle()
        assert runtime.online
        with database.begin() as conn:
            task(conn, ["android", "ios"], auto_assign=True)
            task(conn, ["browser"], browser=BrowserExecution(url="http://localhost/"))
            assert all(service.schedule_one(conn) for _ in range(3))
            db.execute(conn, "UPDATE commands SET dispatch_ready=true")
        host.cycle()  # Each matching adapter acknowledges its prepare command.
        host.cycle()  # Flush all acknowledgements through the same generation.
        assert runtime.online
        assert {w.runtime.generation for w in host.workers.values()} == {1}
        with database.begin() as conn:
            assert db.one(conn, "SELECT count(*) n FROM node_runtime_sessions")["n"] == 1
            assert db.one(conn, "SELECT count(*) n FROM attempts WHERE state='starting'")["n"] == 3
            commands = db.rows(
                conn, "SELECT payload FROM commands WHERE payload->>'kind'='execute'"
            )
            assert {cmd["payload"]["content"]["device_platform"] for cmd in commands} == set(
                resources
            )
    finally:
        host.close()


def test_resource_configuration_rejects_duplicate_cross_platform_serials(monkeypatch):
    monkeypatch.setenv("NODE_ID", "host")
    monkeypatch.setenv("NODE_ANDROID_SERIALS", "DUPLICATE")
    monkeypatch.setenv("NODE_IOS_SERIAL", "DUPLICATE")
    with pytest.raises(ValueError, match="unique"):
        resource_config()
