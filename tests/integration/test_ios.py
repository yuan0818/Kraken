from uuid import UUID, uuid4

from control_plane.entrypoints.api import app
from control_plane.infrastructure import db
from control_plane.modules import service, tasks
from fastapi.testclient import TestClient
from platform_contracts.tasks import CreateTask, SaveTask, TaskConfiguration


def inventory(client, **overrides):
    body = dict(
        node_id="ios-node",
        serial="MOCK-IOS-0001",
        state="ready",
        automation_state="ready",
        artemis_state="ready",
        model="Mock iPhone",
        os_version="mock",
        capabilities=["screenshot", "tap", "mjpeg"],
    )
    body.update(overrides)
    return client.post("/api/nodes/ios-inventory", json=body)


def test_ios_inventory_platform_ownership_and_readiness(database):
    c = TestClient(app)
    d = inventory(c).json()
    assert d["platform"] == "ios"
    assert inventory(c, node_id="other-node").status_code == 409
    assert c.post("/api/nodes/register", json={"node_id": "ios-node"}).status_code == 409
    assert inventory(c, state="locked").status_code == 200
    assert c.post(f"/api/devices/{d['id']}/remote/lease", json={}).status_code == 409
    with database.begin() as conn:
        device = db.one(conn, "SELECT * FROM devices WHERE id=:id", id=d["id"])
        assert device["adb_state"] is None and device["artemis_state"] == "unavailable"


def test_ios_remote_fencing_commands_and_history(database):
    c = TestClient(app)
    d = inventory(c, artemis_state="unavailable").json()
    base = f"/api/devices/{d['id']}/remote"
    token = c.post(base + "/lease", json={}).json()["token"]
    hdr = {"X-Control-Token": token}
    assert c.post(base + "/lease", json={}).status_code == 409
    assert (
        c.post(base + "/actions", headers=hdr, json={"kind": "shell", "command": "ls"}).status_code
        == 409
    )
    assert (
        c.post(base + "/actions", headers=hdr, json={"kind": "key", "key": "BACK"}).status_code
        == 409
    )
    assert (
        c.post(base + "/actions", headers=hdr, json={"kind": "tap", "x": 0.5, "y": 0.5}).status_code
        == 409
    )
    response = c.post(
        base + "/actions", headers=hdr, json={"kind": "device_command", "command": "device info"}
    )
    assert response.status_code == 200, response.text
    action = c.get("/api/nodes/ios-node/remote/MOCK-IOS-0001").json()
    assert action["id"] == response.json()["id"]
    c.post(
        f"/api/nodes/ios-node/remote/MOCK-IOS-0001/{action['id']}",
        json={"result": {"stdout": "Mock iPhone", "exit_code": 0}},
    )
    history = c.get(base + "/commands").json()["items"]
    assert len(history) == 1 and history[0]["result"]["stdout"] == "Mock iPhone"
    c.post(base + "/lease", headers=hdr, json={"close": True})
    assert (
        c.post(base + "/actions", headers=hdr, json={"kind": "key", "key": "HOME"}).status_code
        == 409
    )


def test_ios_schedule_requires_platform_and_ready_engine(database, tmp_path):
    c = TestClient(app)
    d = inventory(c, artemis_state="unavailable").json()
    with database.begin() as conn:
        case = service.create_case(conn, "iOS verification")
        v = service.add_version(
            conn,
            case["id"],
            {
                "title": "iOS",
                "target": "ios_os",
                "device_platform": "ios",
                "steps": ["Open Settings"],
                "assertions": ["Settings is visible"],
            },
        )
        service.set_stable(conn, case["id"], v["id"])
        task = tasks.create(conn, CreateTask(name="iOS run", request_id=uuid4()), "anonymous")
        saved = tasks.save(
            conn,
            task["id"],
            SaveTask(
                expected_revision=1,
                name="iOS run",
                case_ids=[case["id"]],
                configuration=TaskConfiguration(target_device_id=UUID(d["id"])),
            ),
            "anonymous",
        )
        tasks.trigger(conn, task["id"], uuid4(), saved["revision"], "anonymous")
        assert not service.schedule_one(conn)
    inventory(c)
    with database.begin() as conn:
        assert service.schedule_one(conn)
        cmd = db.one(conn, "SELECT payload FROM commands")["payload"]
        assert cmd["device_platform"] == "ios" and cmd["simulation"] is False
        assert not service.matches_device({"target": "android_os"}, [], "ios")
        assert not service.matches_device({"target": "ios_os"}, [], "android")
    assert c.post(f"/api/devices/{d['id']}/remote/lease", json={}).status_code == 409
    from node_agent.spool import Spool
    from node_agent.transport.client import RuntimeClient
    from platform_contracts.models import Command

    runtime = RuntimeClient(c, "ios-node", Spool(tmp_path, "ios-node", "MOCK-IOS-0001"))
    with database.begin() as conn:
        db.execute(conn, "UPDATE commands SET dispatch_ready=true")
    prepare = Command.model_validate(runtime.refresh()[0]["command"])
    runtime.claim(prepare)
    runtime.spool.event(prepare, "ready")
    runtime.refresh()
    with database.begin() as conn:
        db.execute(conn, "UPDATE commands SET dispatch_ready=true")
    execute = Command.model_validate(runtime.refresh()[0]["command"])
    assert execute.kind == "execute" and execute.device_platform == "ios"
    assert execute.content.device_platform == "ios"
    assert runtime.claim(execute)["start"] is True
    runtime.spool.event(execute, "started")
    assert runtime.refresh()[0]["state"] == "running"
    with database.begin() as conn:
        service.cancel(conn, execute.attempt_id)
        cancel = db.one(conn, "SELECT payload FROM commands WHERE payload->>'kind'='cancel'")[
            "payload"
        ]
        assert cancel["device_platform"] == "ios"


def test_ios_mjpeg_relay_and_disconnect_clear_cached_frame(database):
    import io

    from control_plane.modules.video import channels
    from kraken_ios.mjpeg import encode_frame
    from PIL import Image

    channels.clear()
    out = io.BytesIO()
    Image.new("RGB", (100, 200), "green").save(out, "JPEG")
    packet = encode_frame(
        out.getvalue(), dict(width=100, height=200, viewport="a" * 24, orientation="PORTRAIT")
    )
    with TestClient(app) as c:
        d = inventory(c).json()
        with c.websocket_connect("/api/nodes/ios-node/video/MOCK-IOS-0001") as producer:
            assert producer.receive_json()["count"] == 0
            with c.websocket_connect(f"/api/devices/{d['id']}/video") as viewer:
                viewer.receive_json()
                assert producer.receive_json()["count"] == 1
                producer.send_bytes(packet)
                assert viewer.receive_bytes() == packet
                producer.send_json({"state": "error", "detail": "Mock source disconnected"})
                assert viewer.receive_json()["state"] == "error"
                assert not channels[d["id"]].gop
            assert producer.receive_json()["count"] == 0


def test_ios_real_http_transport_through_node_action_and_receipt(database, monkeypatch, tmp_path):
    """Protocol integration only: the local HTTP server below is NOT an iPhone."""
    import base64
    import io
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from kraken_ios import AppiumDevice
    from node_agent.devices.remote import execute
    from PIL import Image

    calls = []
    image = io.BytesIO()
    Image.new("RGB", (100, 200), "blue").save(image, "PNG")

    class MockAppium(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value):
            body = json.dumps({"value": value}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.endswith("/mock-session"):
                value = {"udid": "MOCK-IOS-0001", "platformName": "iOS"}
            elif self.path.endswith("/window/rect"):
                value = {"width": 100, "height": 200, "x": 0, "y": 0}
            elif self.path.endswith("/orientation"):
                value = "PORTRAIT"
            elif self.path.endswith("/screenshot"):
                value = base64.b64encode(image.getvalue()).decode()
            else:
                value = None
            self.respond(value)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            calls.append((self.path, data))
            self.respond({"sessionId": "mock-session"} if self.path == "/session" else None)

        def do_DELETE(self):
            calls.append((self.path, None))
            self.respond(None)

    server = ThreadingHTTPServer(("127.0.0.1", 0), MockAppium)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("IOS_APPIUM_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("IOS_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setenv("NODE_DEVICE_PLATFORM", "ios")
    device = AppiumDevice("MOCK-IOS-0001")
    try:
        device.start()
        frame = execute("MOCK-IOS-0001", {"kind": "frame"})
        c = TestClient(app)
        d = inventory(c).json()
        base = f"/api/devices/{d['id']}/remote"
        token = c.post(base + "/lease", json={}).json()["token"]
        response = c.post(
            base + "/actions",
            headers={"X-Control-Token": token},
            json={
                "kind": "swipe",
                "x": 0.5,
                "y": 0.95,
                "x2": 0.5,
                "y2": 0.5,
                "duration_ms": 400,
                "hold_ms": 800,
                "viewport": frame["viewport"],
            },
        )
        assert response.status_code == 200
        action = c.get("/api/nodes/ios-node/remote/MOCK-IOS-0001").json()
        result = execute("MOCK-IOS-0001", action["payload"])
        c.post(f"/api/nodes/ios-node/remote/MOCK-IOS-0001/{action['id']}", json={"result": result})
        assert c.get(base + "/actions/" + action["id"]).json()["state"] == "done"
        touch = next(
            data["actions"][0]["actions"]
            for path, data in calls
            if path.endswith("/actions") and data
        )
        assert touch[3]["duration"] == 800 and touch[-1]["type"] == "pointerUp"
        assert calls[-1] == ("/session/mock-session/actions", None)
    finally:
        device.close()
        server.shutdown()
        thread.join()
        server.server_close()
