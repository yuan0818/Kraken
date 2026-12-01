from unittest.mock import Mock

from node_agent.devices import remote


def test_remote_input_uses_per_resource_platform_and_shared_lock_bridge(monkeypatch):
    bridge = Mock()
    bridge.stdout.readline.return_value = b'{"ok": true}\n'
    warm = Mock(return_value=bridge)
    monkeypatch.setattr(remote, "warm_input", warm)
    monkeypatch.setattr(remote.select, "select", lambda *args: ([bridge.stdout], [], []))
    # No non-frame operation may bypass the input bridge's DeviceExecutionLock.
    monkeypatch.setattr(remote, "execute", Mock(side_effect=AssertionError("unlocked input")))
    for serial, platform in [("IOS-000001", "ios"), ("ANDROID-001", "android")]:
        assert remote.perform(serial, {"kind": "key", "key": "HOME"}, platform=platform) == {
            "ok": True
        }
        warm.assert_called_with(serial, platform=platform)


def test_input_bridges_receive_distinct_platforms_without_mutating_host_environment(monkeypatch):
    monkeypatch.setenv("ARTEMIS_PYTHON", "/fixture/python")
    monkeypatch.setenv("ARTEMIS_ROOT", "/fixture/engine")
    monkeypatch.setenv("NODE_DEVICE_PLATFORM", "android")
    monkeypatch.setattr(remote, "_bridges", {})
    process = Mock()
    process.poll.return_value = None
    popen = Mock(return_value=process)
    monkeypatch.setattr(remote.subprocess, "Popen", popen)
    remote.warm_input("IOS-000001", platform="ios")
    assert popen.call_args.kwargs["env"]["NODE_DEVICE_PLATFORM"] == "ios"
    remote.warm_input("ANDROID-001", platform="android")
    assert popen.call_args.kwargs["env"]["NODE_DEVICE_PLATFORM"] == "android"
    assert remote.os.environ["NODE_DEVICE_PLATFORM"] == "android"
