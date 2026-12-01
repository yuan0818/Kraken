"""iOS inventory and demand-driven WDA MJPEG relay."""

import asyncio
import json
import os
from urllib.parse import urlsplit

import httpx
from kraken_ios import AppiumDevice
from kraken_ios.mjpeg import MjpegParser, encode_frame
from platform_contracts.models import IOSObservation
from websockets.asyncio.client import connect


def observation(node, serial, device, error=None, engine_state="unavailable"):
    if error:
        return IOSObservation(
            node_id=node, serial=serial, state="unavailable", reason=str(error)[:500]
        )
    info = device.info()
    # A running Appium session alone is not proof that the phone is unlocked.
    if device.request("GET", "/appium/device/is_locked"):
        return IOSObservation(node_id=node, serial=serial, state="locked", reason="请解锁 iPhone")
    device.geometry()
    return IOSObservation(
        node_id=node,
        serial=serial,
        state="ready",
        automation_state="ready",
        model=info.get("model"),
        os_version=info.get("systemVersion") or info.get("ProductVersion"),
        artemis_state=engine_state,
        capabilities=["screenshot", "mjpeg", "tap", "swipe", "text", "home", "app", "source"],
    )


async def ios_video_transport(base, node, serial):
    url = os.getenv("IOS_MJPEG_URL", "http://127.0.0.1:9100")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("IOS_MJPEG_URL must be a loopback HTTP endpoint forwarded by Appium")
    uri = (
        base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        + f"/api/nodes/{node}/video/{serial}"
    )
    while True:
        try:
            async with connect(uri) as ws:
                sender = None

                async def send():
                    device = AppiumDevice(serial)
                    try:
                        caps = await asyncio.to_thread(device.attach)
                        port = int(
                            caps.get("appium:mjpegServerPort", caps.get("mjpegServerPort", 9100))
                        )
                        if (parsed.port or 80) != port:
                            raise ValueError(
                                "IOS_MJPEG_URL port must match this Appium session's mjpegServerPort"
                            )
                        await ws.send(json.dumps({"state": "starting", "backend": "mjpeg"}))
                        async with httpx.AsyncClient(
                            timeout=httpx.Timeout(10), trust_env=False
                        ) as client:
                            async with client.stream("GET", url) as response:
                                response.raise_for_status()
                                parser = MjpegParser()
                                async for chunk in response.aiter_bytes():
                                    frames = parser.feed(chunk)
                                    if not frames:
                                        continue
                                    geometry = await asyncio.to_thread(device.geometry)
                                    packet = await asyncio.to_thread(
                                        encode_frame, frames[-1], geometry
                                    )
                                    if packet:
                                        await ws.send(packet)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        await ws.send(json.dumps({"state": "error", "detail": str(exc)[:300]}))
                        await ws.close()
                    finally:
                        device.close()

                try:
                    async for message in ws:
                        state = json.loads(message)
                        if state.get("type") != "viewers":
                            continue
                        if state["count"] and (sender is None or sender.done()):
                            sender = asyncio.create_task(send())
                        elif not state["count"] and sender:
                            sender.cancel()
                            await asyncio.gather(sender, return_exceptions=True)
                            sender = None
                            await ws.send(json.dumps({"state": "stopped"}))
                        # On source failure reconnect the transport so current viewers retry.
                        if sender and sender.done():
                            break
                finally:
                    if sender:
                        sender.cancel()
                        await asyncio.gather(sender, return_exceptions=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(2)
