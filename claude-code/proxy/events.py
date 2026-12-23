"""Anthropic stream events as bytes."""
import json

PING = b'event: ping\ndata: {"type": "ping"}\n\n'


def sse(event):
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


def _delta(index, **delta):
    return {"type": "content_block_delta", "index": index, "delta": delta}


def block_events(index, block):
    """A finished content block as the events a client reads it from."""
    kind, start, deltas = block.get("type"), block, []
    if kind == "text":
        start = {**block, "text": ""}
        deltas = [_delta(index, type="text_delta", text=block.get("text") or "")]
    elif kind == "thinking":
        start = {"type": "thinking", "thinking": "", "signature": ""}
        deltas = [_delta(index, type="thinking_delta", thinking=block.get("thinking") or ""),
                  _delta(index, type="signature_delta", signature=block.get("signature") or "")]
    elif kind in ("tool_use", "server_tool_use"):
        start = {**block, "input": {}}
        deltas = [_delta(index, type="input_json_delta",
                         partial_json=json.dumps(block.get("input") or {}, ensure_ascii=False))]
    return b"".join(map(sse, [{"type": "content_block_start", "index": index, "content_block": start}, *deltas,
                              {"type": "content_block_stop", "index": index}]))
