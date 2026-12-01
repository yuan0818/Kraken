import { useEffect, useRef, useState } from "react";
import { useRemoteGesture } from "./remote-gesture";
import { parseIOSFrame } from "./ios-frame";

export function IOSScreen({
  id,
  enabled,
  onGesture,
}: {
  id: string;
  enabled: boolean;
  onGesture: (p: object) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const geometry = useRef({ width: 0, height: 0, viewport: "" });
  const received = useRef(0);
  const [status, setStatus] = useState("正在连接 iOS 画面");
  const [fresh, setFresh] = useState(false);
  const gestures = useRemoteGesture<HTMLCanvasElement>(
    enabled && fresh,
    () => geometry.current,
    onGesture,
  );
  useEffect(() => {
    let stopped = false;
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout>;
    let latest: ArrayBuffer | undefined;
    let decoding = false;
    let generation = 0;
    received.current = 0;
    setFresh(false);
    async function draw(epoch: number) {
      if (decoding) return;
      decoding = true;
      try {
        while (latest && !stopped && generation === epoch) {
          const packet = latest;
          latest = undefined;
          const frame = parseIOSFrame(packet);
          const bitmap = await createImageBitmap(
            new Blob([frame.jpeg], { type: "image/jpeg" }),
          );
          try {
            if (stopped || generation !== epoch) return;
            if (bitmap.width !== frame.width || bitmap.height !== frame.height)
              throw new Error("iOS 画面尺寸不匹配");
            const el = canvas.current;
            if (el) {
              el.width = frame.width;
              el.height = frame.height;
              el.getContext("2d")?.drawImage(bitmap, 0, 0);
              geometry.current = {
                width: frame.width,
                height: frame.height,
                viewport: frame.viewport,
              };
              received.current = Date.now();
              setFresh(true);
              setStatus(`${frame.width} × ${frame.height} · iOS 实时预览`);
            }
          } finally {
            bitmap.close();
          }
        }
      } catch (error) {
        setFresh(false);
        setStatus(String(error));
        socket?.close();
      } finally {
        decoding = false;
        if (latest && !stopped) void draw(generation);
      }
    }
    function connect() {
      const epoch = ++generation;
      socket = new WebSocket(
        `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/api/devices/${id}/video`,
      );
      socket.binaryType = "arraybuffer";
      socket.onmessage = (event) => {
        if (typeof event.data === "string") {
          try {
            const message = JSON.parse(event.data);
            if (message.state !== "streaming")
              setStatus(message.detail || "等待 iOS 画面");
            if (["error", "stopped", "offline"].includes(message.state)) {
              received.current = 0;
              setFresh(false);
            }
          } catch {
            setStatus("画面状态无效");
          }
        } else {
          latest = event.data;
          void draw(epoch);
        }
      };
      socket.onclose = () => {
        generation++;
        latest = undefined;
        setFresh(false);
        received.current = 0;
        if (!stopped) retry = setTimeout(connect, 2000);
      };
    }
    connect();
    const timer = setInterval(() => {
      if (Date.now() - received.current > 3000) setFresh(false);
    }, 500);
    return () => {
      stopped = true;
      generation++;
      clearTimeout(retry);
      clearInterval(timer);
      latest = undefined;
      if (socket) {
        socket.onclose = null;
        socket.onmessage = null;
        socket.close();
      }
    };
  }, [id]);
  return (
    <>
      <p style={{ color: "white" }} role="status">
        {status}
        {!fresh && " · 操作暂停"}
      </p>
      <canvas
        ref={canvas}
        aria-label="iOS 设备画面"
        style={{
          maxWidth: "100%",
          maxHeight: "58vh",
          touchAction: "none",
          opacity: fresh ? 1 : 0.5,
        }}
        {...gestures}
      />
    </>
  );
}
