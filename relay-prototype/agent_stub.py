"""Stub laptop agent: proves console -> relay -> agent -> console.
Real agent spawns freefall-windows / talks to the brain MCP tools and
streams real frames. This one answers tasks with a fake result + frame.
"""
import asyncio, base64, io, json, sys
from websockets.asyncio.client import connect
from PIL import Image, ImageDraw

def fake_frame(text):
    img = Image.new("RGB", (960, 540), (24, 24, 32))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, 920, 500], outline=(120, 200, 255), width=3)
    d.text((60, 60), "Freefall stub agent", fill=(255, 255, 255))
    d.text((60, 100), text[:90], fill=(180, 220, 255))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()

async def main():
    url, code = sys.argv[1], sys.argv[2]
    async with connect(url) as ws:
        await ws.send(json.dumps({"code": code, "role": "agent"}))
        print("agent joined", await ws.recv(), flush=True)
        async for raw in ws:
            m = json.loads(raw)
            if m.get("type") == "pairing_request":
                # Stub auto-approves exactly what was requested.
                await ws.send(json.dumps({
                    "type": "pairing_decision",
                    "request_id": m["request_id"], "approve": True,
                    "scopes": m.get("requested_scopes") or [],
                    "ttl_seconds": 1800}))
            elif m.get("type") == "task":
                await ws.send(json.dumps({"type": "screen",
                    "jpeg_b64": fake_frame(m.get("text", ""))}))
                await ws.send(json.dumps({"type": "result", "ok": True,
                    "mode": m.get("mode"), "text": m.get("text"),
                    "summary": "stub executed (dry proof of loop)"}))
            elif m.get("type") == "stop":
                await ws.send(json.dumps({"type": "result", "ok": True,
                    "summary": "stopped"}))

if __name__ == "__main__":
    asyncio.run(main())
