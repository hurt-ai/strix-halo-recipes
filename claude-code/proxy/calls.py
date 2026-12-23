"""Tool calls the model wrote as text."""
import json
import uuid

from events import sse

#: How gufo streams NemoChonk's token between a tool's name and its arguments.
CALL_ARGS = "<[ARGS]>"


def call_in_text(text, tools):
    """(name, arguments as JSON) when the whole `text` is a call to one of `tools`, else None."""
    name, mark, args = text.partition(CALL_ARGS)
    if not mark or name not in tools:
        return None
    try:
        return (name, args) if isinstance(json.loads(args), dict) else None
    except ValueError:
        return None


class CallRepair:
    """Turn a text block that is one whole call, `NAME<[ARGS]>{json}`, into the tool call the model meant.

    NemoChonk now and then leaves out the token that opens a call; gufo then passes the call on as text and the
    head stops. A text block is held only while it can still be such a call to a tool of this request.
    """

    def __init__(self, tools):
        self.tools, self.tail, self.held, self.text, self.repaired = tuple(tools), b"", None, "", 0

    def feed(self, chunk):
        *events, self.tail = (self.tail + chunk).split(b"\n\n")
        return b"".join(self._event(raw + b"\n\n") for raw in events)

    def end(self):
        out, self.tail = self._release() + self.tail, b""
        return out

    def _event(self, raw):
        try:
            event = json.loads(raw.split(b"data:", 1)[1])
            return self._read(event, raw)
        except (LookupError, ValueError, TypeError, AttributeError):
            return self._pass(raw)

    def _read(self, event, raw):
        """Every field is read before the state changes: an event that lacks one is passed on as it came."""
        kind = event.get("type")
        if kind == "content_block_start" and event["content_block"].get("type") == "text":
            text = event["content_block"].get("text") or ""
            out, self.held, self.text = self._release(), [raw], text
            return out
        if self.held and kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
            self.text += event["delta"]["text"]
            self.held.append(raw)
            return b"" if self._may_be_call() else self._release()
        if self.held and kind == "content_block_stop":
            call = call_in_text(self.text, self.tools)
            if call is None:
                return self._release() + raw
            out = self._as_tool_use(event["index"], *call) + raw
            self.held, self.repaired = None, self.repaired + 1
            return out
        if kind == "message_delta" and self.repaired and event["delta"].get("stop_reason") == "end_turn":
            event["delta"]["stop_reason"] = "tool_use"
            return self._release() + sse(event)
        return self._pass(raw)

    def _pass(self, raw):
        """An event that says nothing about the block (a ping) waits behind it, so the order holds."""
        if self.held:
            self.held.append(raw)
            return b""
        return raw

    def _release(self):
        out, self.held = b"".join(self.held or ()), None
        return out

    def _may_be_call(self):
        openings = [name + CALL_ARGS for name in self.tools]
        return any(o.startswith(self.text) or self.text.startswith(o) for o in openings)

    def _as_tool_use(self, index, name, args):
        block = {"type": "tool_use", "id": f"call_{uuid.uuid4().hex[:20]}", "name": name, "input": {}}
        return (sse({"type": "content_block_start", "index": index, "content_block": block})
                + sse({"type": "content_block_delta", "index": index,
                               "delta": {"type": "input_json_delta", "partial_json": args}}))
