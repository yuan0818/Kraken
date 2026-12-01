import test from "node:test";
import assert from "node:assert/strict";
import { parseIOSFrame } from "../src/ios-frame.ts";

test("iOS frame envelope keeps geometry and JPEG together", () => {
  const meta = new TextEncoder().encode(
    JSON.stringify({ width: 390, height: 844, viewport: "a".repeat(24) }),
  );
  const packet = new Uint8Array(4 + meta.length + 4);
  new DataView(packet.buffer).setUint32(0, meta.length);
  packet.set(meta, 4);
  packet.set([255, 216, 255, 217], 4 + meta.length);
  const frame = parseIOSFrame(packet.buffer);
  assert.equal(frame.width, 390);
  assert.equal(frame.viewport, "a".repeat(24));
  assert.throws(() => parseIOSFrame(packet.buffer.slice(0, -1)));
  new DataView(packet.buffer).setUint32(0, 999999);
  assert.throws(() => parseIOSFrame(packet.buffer));
});
