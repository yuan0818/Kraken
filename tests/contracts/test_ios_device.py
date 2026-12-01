import base64
import io
import json

import httpx
import pytest
from kraken_ios import AppiumDevice, IOSUnavailable
from kraken_ios.mjpeg import MjpegParser, decode_frame, encode_frame
from PIL import Image


@pytest.fixture
def phone(tmp_path):
    calls = []
    state = {"orientation": "PORTRAIT", "udid": "MOCK-IOS-0001", "fail_input": False}
    png = io.BytesIO()
    Image.new("RGB", (390, 844), "blue").save(png, "PNG")

    def handle(request):
        data = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, data))
        path = request.url.path
        if path == "/session":
            value = {"sessionId": "mock-session"}
        elif path == "/session/mock-session":
            value = {"udid": state["udid"], "platformName": "iOS"}
        elif path.endswith("/window/rect"):
            value = {"x": 0, "y": 0, "width": 390, "height": 844}
        elif path.endswith("/orientation"):
            value = state["orientation"]
        elif path.endswith("/screenshot"):
            value = base64.b64encode(png.getvalue()).decode()
        elif path.endswith("/element/active"):
            value = {"element-6066-11e4-a52e-4f735466cecf": "field"}
        elif path.endswith("/actions") and request.method == "POST" and state["fail_input"]:
            raise httpx.ReadTimeout("reply lost", request=request)
        else:
            value = None
        return httpx.Response(200, json={"value": value})

    device = AppiumDevice(
        state["udid"],
        session_file=tmp_path / "session.json",
        client=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    return device, calls, state


def test_session_identity_and_non_destructive_creation(phone):
    device, calls, state = phone
    device.start({"appium:udid": "WRONG", "appium:noReset": False})
    caps = calls[0][2]["capabilities"]["alwaysMatch"]
    assert caps["appium:udid"] == state["udid"]
    assert caps["appium:noReset"] is True and caps["appium:fullReset"] is False
    assert device.path.stat().st_mode & 0o777 == 0o600
    device.start()
    assert sum(path == "/session" for _, path, _ in calls) == 1
    state["udid"] = "WRONG-PHONE"
    with pytest.raises(IOSUnavailable, match="身份"):
        device.start()
    assert sum(path == "/session" for _, path, _ in calls) == 1


def test_input_coordinates_hold_unicode_and_rotation(phone):
    device, calls, state = phone
    device.start()
    frame = device.screenshot()
    device.execute(
        {
            "kind": "swipe",
            "x": 0.5,
            "y": 1,
            "x2": 0.5,
            "y2": 0.5,
            "duration_ms": 400,
            "hold_ms": 800,
            "viewport": frame["viewport"],
        }
    )
    actions = next(
        data["actions"][0]["actions"]
        for method, path, data in calls
        if path.endswith("/actions") and method == "POST"
    )
    assert [a["type"] for a in actions] == [
        "pointerMove",
        "pointerDown",
        "pointerMove",
        "pause",
        "pointerUp",
    ]
    assert actions[0]["y"] == 843 and actions[3]["duration"] == 800
    device.execute({"kind": "text", "text": "中文🙂"})
    assert calls[-1][2]["text"] == "中文🙂"
    state["orientation"] = "LANDSCAPE"
    count = len(calls)
    with pytest.raises(IOSUnavailable, match="过期"):
        device.execute({"kind": "tap", "x": 0.5, "y": 0.5, "viewport": frame["viewport"]})
    assert not any(method == "POST" for method, _, _ in calls[count:])


def test_no_input_retry_and_touch_release_on_timeout(phone):
    device, calls, state = phone
    device.start()
    state["fail_input"] = True
    with pytest.raises(httpx.ReadTimeout):
        device.execute(
            {"kind": "tap", "x": 0.5, "y": 0.5, "viewport": device.geometry()["viewport"]}
        )
    assert [(method, path) for method, path, _ in calls if path.endswith("/actions")] == [
        ("POST", "/session/mock-session/actions"),
        ("DELETE", "/session/mock-session/actions"),
    ]


def test_uncertain_attach_does_not_start_second_session(phone):
    device, calls, state = phone
    device.start()

    def fail(request):
        raise httpx.ConnectError("unreachable", request=request)

    device.http = httpx.Client(transport=httpx.MockTransport(fail))
    with pytest.raises(httpx.ConnectError):
        device.start()
    assert device.path.exists()


def test_reject_shell_and_destructive_session_options(phone):
    device, _, _ = phone
    with pytest.raises(ValueError):
        device.start({"appium:app": "/tmp/app.ipa"})
    device.start()
    with pytest.raises(ValueError):
        device.execute({"kind": "shell", "command": "ls"})
    with pytest.raises(ValueError):
        device.command("app launch com.example.app; rm -rf /")
    with pytest.raises(ValueError):
        device.execute({"kind": "key", "key": "BACK"})


def test_fragmented_mjpeg_and_rotation_boundary():
    stream = io.BytesIO()
    Image.new("RGB", (100, 200), "green").save(stream, "JPEG")
    jpeg = stream.getvalue()
    multipart = (
        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
        + str(len(jpeg)).encode()
        + b"\r\n\r\n"
        + jpeg
        + b"\r\n"
    )
    parser = MjpegParser()
    frames = []
    for i in range(0, len(multipart * 2), 17):
        frames.extend(parser.feed((multipart * 2)[i : i + 17]))
    assert frames == [jpeg, jpeg]
    geometry = {"width": 100, "height": 200, "viewport": "a" * 24, "orientation": "PORTRAIT"}
    packet = encode_frame(jpeg, geometry)
    meta, decoded = decode_frame(packet)
    assert decoded == jpeg and meta["width"] == 100
    assert encode_frame(jpeg, {**geometry, "width": 200, "height": 100}) is None
    with pytest.raises(ValueError):
        decode_frame(packet[:-2])
    with pytest.raises(ValueError):
        MjpegParser().feed(b"--frame\r\nContent-Length: 99999999\r\n\r\n")


def test_uncertain_session_creation_is_not_retried(phone):
    device, calls, _ = phone

    def fail(request):
        calls.append(request.method)
        raise httpx.ReadTimeout("create outcome unknown", request=request)

    device.http = httpx.Client(transport=httpx.MockTransport(fail))
    with pytest.raises(httpx.ReadTimeout):
        device.start()
    with pytest.raises(IOSUnavailable, match="结果未知"):
        device.start()
    assert calls == ["POST"]
