export function parseIOSFrame(packet: ArrayBuffer) {
  if (packet.byteLength < 9 || packet.byteLength > 2_000_000)
    throw new Error("Invalid iOS frame length");
  const size = new DataView(packet).getUint32(0);
  if (!size || size >= 4096 || size + 8 > packet.byteLength)
    throw new Error("Invalid iOS frame header");
  const meta = JSON.parse(new TextDecoder().decode(packet.slice(4, 4 + size)));
  if (
    ![meta.width, meta.height].every(
      (v) => Number.isInteger(v) && v > 0 && v <= 10000,
    ) ||
    !/^[a-f0-9]{24}$/.test(meta.viewport)
  )
    throw new Error("Invalid iOS frame geometry");
  const jpeg = packet.slice(4 + size);
  const bytes = new Uint8Array(jpeg);
  if (
    bytes[0] !== 255 ||
    bytes[1] !== 216 ||
    bytes[bytes.length - 2] !== 255 ||
    bytes[bytes.length - 1] !== 217
  )
    throw new Error("Invalid JPEG frame");
  return {
    width: meta.width as number,
    height: meta.height as number,
    viewport: meta.viewport as string,
    jpeg,
  };
}
