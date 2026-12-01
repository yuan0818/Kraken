"""UDID-bound Appium session, owned by the node and attached by the engine.

Never replay a failed input. A lost reply means its effect is unknown.
"""

import base64
import hashlib
import io
import json
import os
import re
import shlex
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image


class IOSUnavailable(RuntimeError):
    pass


class AppiumDevice:
    def __init__(self, udid, url=None, session_file=None, *, client=None):
        if not re.fullmatch(r"[A-Za-z0-9-]{8,80}", udid):
            raise ValueError("iOS UDID is required")
        self.udid = udid
        self.url = (url or os.getenv("IOS_APPIUM_URL", "http://127.0.0.1:4723")).rstrip("/")
        parsed = urlsplit(self.url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Appium must listen on the node's loopback HTTP interface")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Appium URL cannot include credentials, query or fragment")
        path = session_file or os.getenv("IOS_SESSION_FILE")
        if not path:
            raise ValueError("IOS_SESSION_FILE must be shared by node and execution engine")
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError("IOS_SESSION_FILE must be an absolute path shared by node and engine")
        self.http = client or httpx.Client(timeout=20, trust_env=False)
        self.session = None
        self.owned = False

    def request(self, method, path, data=None, *, session=True, timeout=20):
        if session and not self.session:
            raise IOSUnavailable("iOS 自动化会话未就绪")
        prefix = f"/session/{self.session}" if session else ""
        response = self.http.request(method, self.url + prefix + path, json=data, timeout=timeout)
        response.raise_for_status()
        value = response.json().get("value")
        if isinstance(value, dict) and value.get("error"):
            raise IOSUnavailable(str(value.get("message") or value["error"])[:500])
        return value

    def attach(self):
        try:
            saved = json.loads(self.path.read_text())
        except (OSError, ValueError) as exc:
            raise IOSUnavailable("等待节点创建 iOS 自动化会话") from exc
        if saved.get("udid") != self.udid or saved.get("url") != self.url:
            raise IOSUnavailable("iOS 会话设备或服务地址不匹配")
        sid = saved.get("session_id", "")
        if not re.fullmatch(r"[A-Za-z0-9-]{1,128}", sid):
            raise IOSUnavailable("iOS 会话标识无效")
        self.session = sid
        caps = self.request("GET", "")
        actual = caps.get("appium:udid", caps.get("udid"))
        if actual != self.udid or str(caps.get("platformName", "")).lower() != "ios":
            self.session = None
            raise IOSUnavailable("Appium 未确认目标 iPhone 身份")
        return caps

    def start(self, extra=None):
        """Only the node creates sessions. Signing values remain deployment-owned."""
        if self.path.exists():
            # An uncertain response must not create a second session on the phone.
            try:
                return self.attach()
            except httpx.HTTPStatusError as exc:
                try:
                    missing = (
                        exc.response.json().get("value", {}).get("error") == "invalid session id"
                    )
                except ValueError:
                    missing = False
                if not missing:
                    raise
                self.session = None
        caps = dict(extra or {})
        forbidden = {
            "app",
            "options",
            "otherApps",
            "permissions",
            "resetLocationService",
            "mjpegScreenshotUrl",
            "bundleId",
            "processArguments",
            "autoLaunch",
            "forceAppLaunch",
            "shouldTerminateApp",
            "enforceAppInstall",
            "resetOnSessionStartOnly",
        }
        if any(k.removeprefix("appium:") in forbidden for k in caps):
            raise ValueError(
                "Node session capabilities cannot install, reset or launch applications"
            )
        # Do not accept configuration that resets the device or selects another UDID.
        caps.update(
            {
                "platformName": "iOS",
                "appium:automationName": "XCUITest",
                "appium:udid": self.udid,
                "appium:noReset": True,
                "appium:fullReset": False,
                "appium:useNewWDA": False,
                "appium:newCommandTimeout": 0,
                "appium:screenshotQuality": 0,
                "appium:autoAcceptAlerts": False,
                "appium:autoDismissAlerts": False,
            }
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        intent = self.path.with_suffix(".creating")
        try:
            intent_fd = os.open(intent, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise IOSUnavailable(
                "上次创建 iOS 会话的结果未知；请核对 Appium 会话后清理创建标记"
            ) from exc
        with os.fdopen(intent_fd, "w") as output:
            json.dump({"udid": self.udid, "url": self.url, "started_at": time.time()}, output)
        # Keep this intent on an unknown POST outcome; never blindly recreate.
        value = self.request(
            "POST",
            "/session",
            {"capabilities": {"alwaysMatch": caps, "firstMatch": [{}]}},
            session=False,
            timeout=180,
        )
        self.session = value["sessionId"]
        self.owned = True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump({"udid": self.udid, "url": self.url, "session_id": self.session}, output)
        temp.replace(self.path)
        try:
            result = self.attach()
            intent.unlink(missing_ok=True)
            return result
        except Exception:
            self.close_session()
            raise

    def mobile(self, name, args=None):
        return self.request(
            "POST", "/execute/sync", {"script": "mobile: " + name, "args": [args or {}]}
        )

    def geometry(self):
        rect = self.request("GET", "/window/rect")
        orientation = self.request("GET", "/orientation")
        if rect.get("width", 0) <= 0 or rect.get("height", 0) <= 0:
            raise IOSUnavailable("iOS 屏幕尺寸不可用")
        token = hashlib.sha256(
            json.dumps([self.session, rect, orientation], sort_keys=True).encode()
        ).hexdigest()[:24]
        return {**rect, "orientation": orientation, "viewport": token}

    def screenshot(self):
        before = self.geometry()
        data = base64.b64decode(self.request("GET", "/screenshot"), validate=True)
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            output = io.BytesIO()
            image.save(output, format="PNG")
        after = self.geometry()
        if before != after or abs(width / height - after["width"] / after["height"]) > 0.02:
            raise IOSUnavailable("屏幕方向已变化，请等待新画面")
        return {
            "png": base64.b64encode(output.getvalue()).decode(),
            "width": width,
            "height": height,
            "viewport": after["viewport"],
            "orientation": after["orientation"],
            "captured_at": time.time(),
        }

    def source(self):
        return self.request("GET", "/source")

    def info(self):
        value = self.mobile("deviceInfo")
        return {**value, "udid": self.udid, "platform": "ios"}

    def actions(self, actions):
        try:
            self.request(
                "POST",
                "/actions",
                {
                    "actions": [
                        {
                            "type": "pointer",
                            "id": "finger",
                            "parameters": {"pointerType": "touch"},
                            "actions": actions,
                        }
                    ]
                },
            )
        finally:
            # Release held touches even when a drag/hold times out; never replay it.
            self.request("DELETE", "/actions")

    def execute(self, payload):
        kind = payload["kind"]
        if kind == "frame":
            return self.screenshot()
        if kind in {"tap", "swipe"}:
            g = self.geometry()
            if payload.get("viewport") != g["viewport"]:
                raise IOSUnavailable("画面已过期或方向已变化，请等待新画面")

            def point(x, y):
                return {
                    "x": round(g.get("x", 0) + max(0, min(1, x)) * (g["width"] - 1)),
                    "y": round(g.get("y", 0) + max(0, min(1, y)) * (g["height"] - 1)),
                }

            steps = [
                {
                    "type": "pointerMove",
                    "duration": 0,
                    "origin": "viewport",
                    **point(payload["x"], payload["y"]),
                },
                {"type": "pointerDown", "button": 0},
            ]
            if kind == "swipe":
                steps.append(
                    {
                        "type": "pointerMove",
                        "origin": "viewport",
                        "duration": payload.get("duration_ms", 350),
                        **point(payload["x2"], payload["y2"]),
                    }
                )
            steps.extend(
                [
                    {"type": "pause", "duration": payload.get("hold_ms", 0) or 80},
                    {"type": "pointerUp", "button": 0},
                ]
            )
            self.actions(steps)
        elif kind == "text":
            element = self.request("GET", "/element/active")
            eid = element["element-6066-11e4-a52e-4f735466cecf"]
            self.request(
                "POST",
                f"/element/{eid}/value",
                {"text": payload["text"], "value": list(payload["text"])},
            )
        elif kind == "key":
            button = {"HOME": "home", "VOLUME_UP": "volumeup", "VOLUME_DOWN": "volumedown"}.get(
                payload["key"]
            )
            if not button:
                raise ValueError("iOS 不支持此系统按键，请使用页面按钮或手势")
            self.mobile("pressButton", {"name": button})
        elif kind == "device_command":
            return self.command(payload["command"])
        else:
            raise ValueError("Unsupported iOS action; arbitrary shell commands are unavailable")
        return {"ok": True}

    def command(self, command):
        parts = shlex.split(command)
        if parts == ["device", "info"]:
            value = self.info()
        elif parts == ["screen", "capture"]:
            value = self.screenshot()
        elif len(parts) == 3 and parts[:2] in (["app", "launch"], ["app", "terminate"]):
            if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+", parts[2]):
                raise ValueError("Invalid App bundle ID")
            value = self.mobile(
                "activateApp" if parts[1] == "launch" else "terminateApp", {"bundleId": parts[2]}
            )
        else:
            raise ValueError(
                "支持：device info、screen capture、app launch <bundle-id>、app terminate <bundle-id>"
            )
        # Keep screenshots out of terminal stdout; the UI renders the attachment.
        return {
            "stdout": "截图已采集"
            if parts == ["screen", "capture"]
            else json.dumps(value, ensure_ascii=False),
            "exit_code": 0,
            **({"screenshot": value} if parts == ["screen", "capture"] else {}),
        }

    def close_session(self):
        if self.owned and self.session:
            self.request("DELETE", "")
            self.path.unlink(missing_ok=True)
        self.session = None

    def close(self):
        self.http.close()
