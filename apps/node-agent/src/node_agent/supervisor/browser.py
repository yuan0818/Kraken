"""Supervise browser capacity with central leases and one engine session per attempt."""

import asyncio
import logging
import os
import signal

import httpx
from node_agent.adapters.artemis import Artemis
from node_agent.adapters.execution_report import upload_execution_reports
from node_agent.devices.lock import LocalLock
from node_agent.spool import Spool, state_directory
from node_agent.supervisor.artemis import PhysicalWorker
from node_agent.transport.client import RuntimeClient, platform_url
from platform_contracts.models import BrowserObservation


async def run():
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    node, base = os.environ["NODE_ID"], platform_url()
    slots = [s.strip() for s in os.environ["ARTEMIS_BROWSER_SLOTS"].split(",") if s.strip()]
    headed = [
        s.strip() for s in os.getenv("ARTEMIS_BROWSER_HEADED_SLOTS", "").split(",") if s.strip()
    ]
    BrowserObservation(
        node_id=node, slots=slots, headed_slots=headed
    )  # Validate before registration.
    directory = state_directory()
    directory.mkdir(parents=True, exist_ok=True)
    owner = LocalLock(directory / "runtime.lock")
    spool = Spool(directory, node)
    workers = []
    try:
        with (
            httpx.Client(
                base_url=os.getenv("ARTEMIS_URL", "http://127.0.0.1:8000"),
                timeout=10,
                trust_env=False,
            ) as engine,
            httpx.Client(base_url=base, timeout=5, trust_env=False) as control,
        ):
            native = Artemis(engine)
            runtime = RuntimeClient(control, node, spool)
            workers = [
                PhysicalWorker(runtime, native, node, slot, control, "browser") for slot in slots
            ]

            def cycle():
                inventory = {
                    "node_id": node,
                    "slots": slots,
                    "headed_slots": headed,
                    "ready": False,
                }
                devices = {}
                runtime.online = False
                try:
                    control.post("/api/nodes/browser-inventory", json=inventory).raise_for_status()
                    jobs = runtime.refresh()
                    # Recover removed slots too, so a capacity reduction cannot abandon their jobs.
                    for job in jobs:
                        if job["serial"] not in {w.serial for w in workers}:
                            workers.append(
                                PhysicalWorker(
                                    runtime, native, node, job["serial"], control, "browser"
                                )
                            )
                    for worker in workers:
                        worker.recover(jobs)
                    capabilities = native.get("/api/run/defaults")
                    devices = {d["serial"]: d for d in native.get("/api/devices")["devices"]}
                    inventory.update(
                        engines=capabilities.get("browser_engines", []),
                        ready=capabilities.get("browser_driver_version") == 2
                        and set(capabilities.get("browser_slots", [])) == set(slots)
                        and set(capabilities.get("browser_headed_slots", [])) == set(headed),
                        unavailable_slots=[
                            s for s in slots if devices.get(s, {}).get("state") != "device"
                        ],
                        busy_slots=[s for s in slots if devices.get(s, {}).get("is_busy")],
                    )
                    if not inventory["ready"]:
                        inventory["reason"] = "执行引擎版本或浏览器实例模式与节点配置不一致"
                    elif inventory["unavailable_slots"]:
                        inventory["reason"] = "部分浏览器实例未就绪，请检查浏览器安装和桌面 DISPLAY"
                    control.post("/api/nodes/browser-inventory", json=inventory).raise_for_status()
                except (httpx.HTTPError, ValueError) as exc:
                    runtime.online = False
                    logging.warning(
                        "Browser node synchronization deferred (%s)", type(exc).__name__
                    )
                for worker in workers:
                    worker.tick(devices.get(worker.serial))

            async def supervise():
                while True:
                    work = asyncio.create_task(asyncio.to_thread(cycle))
                    try:
                        await asyncio.shield(work)
                    except asyncio.CancelledError:
                        await asyncio.gather(work, return_exceptions=True)
                        raise
                    await asyncio.sleep(1)

            async with asyncio.TaskGroup() as group:
                group.create_task(supervise())
                group.create_task(upload_execution_reports(spool, base, node, str(engine.base_url)))
    finally:
        for worker in workers:
            worker.close()
        owner.close()


def main():
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
