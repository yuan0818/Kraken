"""One host identity and central runtime for Android, iOS and browser resources."""

import asyncio
import json
import logging
import os
import signal
from pathlib import Path

import httpx
from node_agent.adapters.artemis import Artemis
from node_agent.adapters.execution_report import upload_execution_reports
from node_agent.devices.lock import LocalLock
from node_agent.devices.observe import inspect_device
from node_agent.devices.remote import perform
from node_agent.devices.video import video_transport
from node_agent.spool import Spool, state_directory
from node_agent.supervisor.artemis import PhysicalWorker
from node_agent.transport.client import RuntimeClient, platform_url
from platform_contracts.models import BrowserObservation


def resource_config():
    def items(name):
        return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]

    resources = {
        "android": items("NODE_ANDROID_SERIALS"),
        "ios": items("NODE_IOS_SERIAL"),
        "browser": items("ARTEMIS_BROWSER_SLOTS"),
    }
    if len(resources["ios"]) > 1:
        raise ValueError("This iOS adapter supports one Appium/WDA endpoint per host runtime")
    serials = sum(resources.values(), [])
    if not serials or len(set(serials)) != len(serials):
        raise ValueError("Configure at least one resource; serials must be unique across platforms")
    if resources["browser"]:
        BrowserObservation(
            node_id=os.environ["NODE_ID"],
            slots=resources["browser"],
            headed_slots=items("ARTEMIS_BROWSER_HEADED_SLOTS"),
        )
    return resources


class HostSupervisor:
    def __init__(self, runtime, native, control, node, resources):
        self.runtime, self.native, self.control, self.node = runtime, native, control, node
        self.resources = resources
        self.workers = {}
        for platform, serials in resources.items():
            for serial in serials:
                self.add_worker(serial, platform)
        self.ios = None
        if resources["ios"]:
            from kraken_ios import AppiumDevice

            self.ios = AppiumDevice(resources["ios"][0])
        self.headed = [
            s.strip() for s in os.getenv("ARTEMIS_BROWSER_HEADED_SLOTS", "").split(",") if s.strip()
        ]

    def add_worker(self, serial, platform):
        self.workers[serial] = PhysicalWorker(
            self.runtime, self.native, self.node, serial, self.control, platform
        )

    def post(self, platform, body):
        route = "adb" if platform == "android" else platform
        self.control.post(f"/api/nodes/{route}-inventory", json=body).raise_for_status()

    def announce(self):
        self.control.post(
            "/api/nodes/host-inventory",
            json={
                "node_id": self.node,
                "platforms": [p for p, serials in self.resources.items() if serials],
            },
        ).raise_for_status()
        # All platforms share one runtime generation; never create one runtime per adapter.
        for serial in self.resources["android"]:
            self.post(
                "android",
                dict(
                    node_id=self.node,
                    serial=serial,
                    state="probe_error",
                    artemis_state="unavailable",
                ),
            )
        for serial in self.resources["ios"]:
            self.post("ios", dict(node_id=self.node, serial=serial, state="unavailable"))
        if self.resources["browser"]:
            self.post(
                "browser",
                dict(
                    node_id=self.node,
                    slots=self.resources["browser"],
                    headed_slots=self.headed,
                    ready=False,
                ),
            )

    def observe(self, devices, capabilities):
        for platform, serials in self.resources.items():
            if platform == "browser":
                if serials:
                    compatible = (
                        capabilities.get("browser_driver_version") == 2
                        and set(capabilities.get("browser_slots", [])) == set(serials)
                        and set(capabilities.get("browser_headed_slots", [])) == set(self.headed)
                    )
                    self.post(
                        "browser",
                        dict(
                            node_id=self.node,
                            slots=serials,
                            headed_slots=self.headed,
                            engines=capabilities.get("browser_engines", []),
                            ready=compatible,
                            busy_slots=[s for s in serials if devices.get(s, {}).get("is_busy")],
                            unavailable_slots=[
                                s for s in serials if devices.get(s, {}).get("state") != "device"
                            ],
                            reason="" if compatible else "执行引擎版本或浏览器实例配置不匹配",
                        ),
                    )
                continue
            for serial in serials:
                device = devices.get(serial, {})
                state = (
                    "busy"
                    if device.get("is_busy")
                    else "ready"
                    if device.get("state") == "device"
                    else "unavailable"
                )
                if platform == "android":
                    observation = inspect_device(self.node, serial)
                else:
                    from node_agent.devices.ios import observation as ios_observation

                    try:
                        try:
                            self.ios.attach()
                        except Exception:
                            if self.workers[serial].jobs or device.get("is_busy"):
                                raise
                            caps = (
                                json.loads(Path(os.environ["IOS_CAPABILITIES_FILE"]).read_text())
                                if os.getenv("IOS_CAPABILITIES_FILE")
                                else {}
                            )
                            self.ios.start(caps)
                        observation = ios_observation(self.node, serial, self.ios)
                    except Exception as exc:
                        observation = ios_observation(self.node, serial, self.ios, error=exc)
                    if capabilities.get("ios_driver_version") != 1:
                        state = "unavailable"
                self.post(platform, {**observation.model_dump(), "artemis_state": state})

    def cycle(self):
        self.runtime.online = False
        devices = {}
        try:
            self.announce()
            jobs = self.runtime.refresh()
            for job in jobs:
                if job["serial"] not in self.workers:
                    self.add_worker(job["serial"], job["platform"])
            for worker in self.workers.values():
                worker.recover(jobs)
            devices = {d["serial"]: d for d in self.native.get("/api/devices")["devices"]}
            capabilities = self.native.get("/api/run/defaults")
            self.observe(devices, capabilities)
        except (httpx.HTTPError, ValueError, OSError) as exc:
            self.runtime.online = False
            logging.warning("Host synchronization deferred (%s)", type(exc).__name__)
        for worker in self.workers.values():
            worker.tick(devices.get(worker.serial))
        if self.runtime.online:
            for platform in ("android", "ios"):
                for serial in self.resources[platform]:
                    self.remote(serial, platform)

    def remote(self, serial, platform):
        try:
            response = self.control.get(f"/api/nodes/{self.node}/remote/{serial}")
            response.raise_for_status()
            action = response.json()
            if not action:
                return
            try:
                if action["payload"]["kind"] != "frame":
                    current = self.native.device(serial)
                    if not current or current.get("is_busy") is not False:
                        raise RuntimeError("执行引擎正在占用设备或设备尚未就绪")
                # Explicit platform per resource; input still acquires the shared engine lock.
                result = perform(serial, action["payload"], platform=platform)
            except Exception as exc:
                result = {"error": str(exc)[:300]}
            self.control.post(
                f"/api/nodes/{self.node}/remote/{serial}/{action['id']}", json={"result": result}
            ).raise_for_status()
        except httpx.HTTPError:
            self.runtime.online = False

    def close(self):
        for worker in self.workers.values():
            worker.close()
        if self.ios:
            self.ios.close()


async def run():
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    resources = resource_config()
    node, base = os.environ["NODE_ID"], platform_url()
    directory = state_directory()
    directory.mkdir(parents=True, exist_ok=True)
    owner = LocalLock(directory / "runtime.lock")
    host = None
    try:
        spool = Spool(directory, node)
        with (
            httpx.Client(
                base_url=os.getenv("ARTEMIS_URL", "http://127.0.0.1:8000"),
                timeout=10,
                trust_env=False,
            ) as engine,
            httpx.Client(base_url=base, timeout=5, trust_env=False) as control,
        ):
            runtime = RuntimeClient(control, node, spool)
            host = HostSupervisor(runtime, Artemis(engine), control, node, resources)

            async def supervise():
                while True:
                    work = asyncio.create_task(asyncio.to_thread(host.cycle))
                    try:
                        await asyncio.shield(work)
                    except asyncio.CancelledError:
                        await asyncio.gather(work, return_exceptions=True)
                        raise
                    await asyncio.sleep(1)

            async with asyncio.TaskGroup() as group:
                group.create_task(supervise())
                group.create_task(upload_execution_reports(spool, base, node, str(engine.base_url)))
                for serial in resources["android"]:
                    group.create_task(video_transport(base, node, serial))
                if resources["ios"]:
                    from node_agent.devices.ios import ios_video_transport

                    group.create_task(ios_video_transport(base, node, resources["ios"][0]))
    finally:
        if host:
            host.close()
        owner.close()


def main():
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
