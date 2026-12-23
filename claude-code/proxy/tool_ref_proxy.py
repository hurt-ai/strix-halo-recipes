"""Anthropic Messages proxy that lets Claude Code's deferred tool loading work against a backend
that refuses `tool_reference` blocks (Halogen 0.17.3: 400 "'tool_reference' is not supported").

Claude Code, with tool search on, sends rarely used tools with `defer_loading: true` and lets the
model find them with its ToolSearch tool; the search result comes back as a `tool_result` holding
`{"type": "tool_reference", "tool_name": ...}`. Anthropic's API expands that reference into the
tool's definition. This proxy does the expansion itself before forwarding:

  strip   - the reference becomes text carrying the tool's full definition, and every deferred tool
            is dropped from `tools`. Halogen renders deferred tools like any other (it ignores
            `defer_loading`), so a tool added to `tools` mid-conversation would change the prompt
            prefix and re-read the whole conversation; with them dropped the prefix never changes.
  inline  - as strip, but deferred tools stay in `tools`.
  undefer - the reference becomes a short text, and the referenced tool loses `defer_loading`.
  off     - forward unchanged (for recording).

In every mode but `off`, mid-conversation `system` messages are made text-only. Claude Code 2.1.325+
puts `tool_addition` / `tool_removal` blocks there when the tool list changes (an MCP server
connects, a deferred tool loads, a session is resumed with a different list), and Halogen answers
400 "a system message may carry text only" (peonist-ai/halogen-flash-server#261). An added tool's
definition travels in the block, not in `tools`, so the block becomes text carrying the definition:
dropped, it would leave the model unaware the tool exists.

Every other path is passed through. Responses are streamed back as they arrive.

Run: uv run --with aiohttp tool_ref_proxy.py --upstream http://host:8731 --port 8741 [--mode inline]
"""
import argparse
import json
import logging
import time
import uuid
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, web

HOP_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "keep-alive",
               "content-encoding"}
log = logging.getLogger("tool_ref_proxy")


def referenced_names(messages):
    names = []
    for msg in messages:
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
                continue
            for part in block["content"]:
                if part.get("type") == "tool_reference" and part.get("tool_name"):
                    names.append(part["tool_name"])
    return names


def tool_definition_text(tool):
    spec = {k: tool[k] for k in ("name", "description", "input_schema") if k in tool}
    return (f"Tool {tool['name']} is now loaded and callable. Its definition:\n"
            + json.dumps(spec, ensure_ascii=False))


DEFINITION_KEYS = ("name", "description", "input_schema")


def tool_change_text(block):
    """Text for a tool_addition/tool_removal block; the tool is the nested `tool` object or the block."""
    tool = block.get("tool") if isinstance(block.get("tool"), dict) else block
    name = tool.get("name") or block.get("tool_name") or "?"
    if block.get("type") == "tool_removal":
        return f"Tool {name} is no longer available."
    spec = {k: tool[k] for k in DEFINITION_KEYS if k in tool}
    if len(spec) > 1:
        return f"Tool {name} is now available and callable. Its definition:\n" + json.dumps(spec, ensure_ascii=False)
    return f"Tool {name} is now available and callable."


def flatten_system_messages(messages):
    """Turn every non-text block of a mid-conversation system message into a text block.

    Returns how many blocks were rewritten. Text blocks keep their fields (cache_control included);
    a block of an unknown type becomes its JSON, so nothing the client sent is silently lost.
    """
    rewritten = 0
    for msg in messages:
        if msg.get("role") != "system" or not isinstance(msg.get("content"), list):
            continue
        parts = []
        for block in msg["content"]:
            if not isinstance(block, dict) or block.get("type") == "text":
                parts.append(block)
                continue
            if block.get("type") in ("tool_addition", "tool_removal"):
                text = tool_change_text(block)
            else:
                text = json.dumps(block, ensure_ascii=False)
            parts.append({"type": "text", "text": text})
            rewritten += 1
        msg["content"] = parts
    return rewritten


def apply_tool_change(block, body):
    """Apply a tool_addition/tool_removal block to `body["tools"]`: gufo only lets the model call declared tools."""
    tool = block.get("tool") if isinstance(block.get("tool"), dict) else block
    definition = tool.get("definition") if tool.get("type") == "tool_definition" else tool
    name = (definition or {}).get("name") or tool.get("name") or block.get("tool_name")
    tools = body.setdefault("tools", [])
    index = next((i for i, t in enumerate(tools) if isinstance(t, dict) and t.get("name") == name), None)
    if block.get("type") == "tool_removal":
        if index is not None:
            tools.pop(index)
        return
    if isinstance(definition, dict) and "input_schema" in definition:
        spec = {k: definition[k] for k in DEFINITION_KEYS if k in definition}
        if index is None:
            tools.append(spec)
        else:
            tools[index] = spec


def system_turn_blocks(msg, body):
    """The text blocks of a system message; its tool changes go into `body["tools"]`."""
    content = msg.get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])
    if body is None:
        return blocks
    changes = [b for b in blocks if isinstance(b, dict) and b.get("type") in ("tool_addition", "tool_removal")]
    for block in changes:
        apply_tool_change(block, body)
    return [b for b in blocks if b not in changes]


def marked(block):
    """A system text block as Claude Code marks one inside user text, so it is not read as the person's words."""
    if not isinstance(block, dict) or block.get("type") != "text":
        return block
    return {**block, "text": f"<system-reminder>\n{block.get('text', '')}\n</system-reminder>"}


def system_turns_to_user(messages, body=None):
    """Move every system message after the first turn into marked user text: Qwen templates allow one leading system turn.

    Its text joins the user message right before it, or becomes a user message of its own after an assistant turn.
    Returns how many messages moved.
    """
    moved, out, seen_turn = 0, [], False
    for msg in messages:
        if msg.get("role") != "system":
            seen_turn = True
            out.append(msg)
            continue
        if not seen_turn:
            out.append(msg)
            continue
        moved += 1
        blocks = [marked(b) for b in system_turn_blocks(msg, body)]
        if not blocks:
            continue
        if out and out[-1].get("role") == "user":
            prev = out[-1]
            if isinstance(prev.get("content"), str):
                prev["content"] = [{"type": "text", "text": prev["content"]}]
            prev["content"].extend(blocks)
        else:
            out.append({"role": "user", "content": blocks})
    messages[:] = out
    return moved


def keep_system_turns(messages, body):
    """Leave system messages where they stand, without their tool changes; an emptied one is dropped. Returns 0 moved."""
    out = []
    for msg in messages:
        if msg.get("role") == "system":
            msg = {**msg, "content": system_turn_blocks(msg, body)}
            if not msg["content"]:
                continue
        out.append(msg)
    messages[:] = out
    return 0


#: Models whose chat template renders a system turn in the middle of a conversation.
TAKES_SYSTEM_TURNS = ("nemochonk",)


def place_system_turns(body, model):
    """Give the mid-conversation system messages the form the served `model` reads. Returns how many became user text."""
    messages = body.get("messages") or []
    if any(name in (model or "").lower() for name in TAKES_SYSTEM_TURNS):
        return keep_system_turns(messages, body)
    return system_turns_to_user(messages, body)


def next_ask(name, answered, now):
    """When to ask the upstream for its model again; an unknown name is asked for on every request.

    Until the name is known NemoChonk's system turns go out as user text, so that failure is not remembered.
    """
    if answered:
        return now + 60
    return now + 10 if name else now


async def served_model(app):
    """The name of the model the upstream serves; the last known one when it does not answer."""
    name, due = app["served"]
    if time.monotonic() < due:
        return name
    try:
        async with app["client"].get(app["upstream"] + "/v1/models", timeout=ClientTimeout(total=5)) as up:
            name = (await up.json(content_type=None))["data"][0]["id"]
    except (ClientError, TimeoutError, ValueError, LookupError, TypeError) as exc:
        log.warning("upstream model is not known: %r", exc)
        app["served"][:] = [name, next_ask(name, False, time.monotonic())]
        return name
    app["served"][:] = [name, next_ask(name, True, time.monotonic())]
    return name


def thinking_display(body, display):
    """Set `thinking.display` to `display`: Crucible takes only `summarized` or `omitted`, Claude Code sends `updates`."""
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and "display" in thinking:
        thinking["display"] = display


def drop_fields(body, names):
    """Remove top-level request fields the upstream refuses (Crucible: `context_management`)."""
    for name in names:
        body.pop(name, None)


LOOP_REMINDER = ("[harness] You have already made this exact call at least twice and got this exact result. "
                 "Repeating it will not change anything. State what the result means, then do something different.")
LOOP_WINDOW, LOOP_REPEATS = 12, 3


def break_loops(messages):
    """Append a reminder to a tool result that is the third of its kind among the last calls.

    Same tool, same input, same result. It depends on the messages alone, so the history is rewritten
    the same way on every turn and the server's prefix cache holds.
    """
    calls, recent, marked = {}, [], 0
    for message in messages:
        content = message.get("content")
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                calls[block.get("id")] = (block.get("name"), json.dumps(block.get("input"), sort_keys=True))
            elif block.get("type") == "tool_result":
                result = block.get("content")
                seen = (calls.get(block.get("tool_use_id")), json.dumps(result, sort_keys=True))
                recent = (recent + [seen])[-LOOP_WINDOW:]
                if recent.count(seen) >= LOOP_REPEATS:
                    text = [{"type": "text", "text": result}] if isinstance(result, str) else list(result or [])
                    block["content"] = text + [{"type": "text", "text": LOOP_REMINDER}]
                    marked += 1
    return marked


def drop_repeated_thinking(messages):
    """Keep the first of word-for-word equal thinking blocks: a model copies a thought it finds many times over.

    The first stays, not the last, so the history already sent never changes and the prefix cache holds.
    Returns how many blocks left.
    """
    seen, dropped = set(), 0
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "thinking" and block.get("thinking"):
                if block["thinking"] in seen:
                    continue
                seen.add(block["thinking"])
            kept.append(block)
        if kept:
            dropped += len(content) - len(kept)
            message["content"] = kept
    return dropped


def rewrite(body, mode):
    """Return the request body with every tool_reference translated; count of references."""
    messages = body.get("messages") or []
    names = referenced_names(messages)
    if mode == "off":
        return body, len(names)
    tools = {t.get("name"): t for t in body.get("tools") or [] if isinstance(t, dict)}
    if mode == "strip" and body.get("tools"):
        body["tools"] = [t for t in body["tools"] if not (isinstance(t, dict) and t.get("defer_loading"))]
    if not names:
        return body, 0
    for msg in messages:
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
                continue
            parts = []
            for part in block["content"]:
                if part.get("type") != "tool_reference":
                    parts.append(part)
                    continue
                name = part.get("tool_name", "")
                tool = tools.get(name)
                if tool is None:
                    text = f"Tool {name} was requested but is not among the available tools."
                elif mode in ("inline", "strip"):
                    text = tool_definition_text(tool)
                else:
                    text = f"Tool {name} is now loaded and callable."
                parts.append({"type": "text", "text": text})
            block["content"] = parts
    if mode == "undefer":
        for name in names:
            if name in tools:
                tools[name].pop("defer_loading", None)
    return body, len(names)


#: How gufo streams NemoChonk's token between a tool's name and its arguments.
CALL_ARGS = "<[ARGS]>"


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
            call = self._call()
            if call is None:
                return self._release() + raw
            out = self._as_tool_use(event["index"], *call) + raw
            self.held, self.repaired = None, self.repaired + 1
            return out
        if kind == "message_delta" and self.repaired and event["delta"].get("stop_reason") == "end_turn":
            event["delta"]["stop_reason"] = "tool_use"
            return self._release() + self._write(event)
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

    def _call(self):
        name, mark, args = self.text.partition(CALL_ARGS)
        if not mark or name not in self.tools:
            return None
        try:
            return (name, args) if isinstance(json.loads(args), dict) else None
        except ValueError:
            return None

    def _as_tool_use(self, index, name, args):
        block = {"type": "tool_use", "id": f"call_{uuid.uuid4().hex[:20]}", "name": name, "input": {}}
        return (self._write({"type": "content_block_start", "index": index, "content_block": block})
                + self._write({"type": "content_block_delta", "index": index,
                               "delta": {"type": "input_json_delta", "partial_json": args}}))

    @staticmethod
    def _write(event):
        return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


async def handle(request):
    app = request.app
    raw = await request.read()
    path_qs = request.rel_url.path_qs
    body_out, tools = raw, []
    if request.method == "POST" and request.path == "/v1/messages" and raw:
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if body is not None:
            if app["record"]:
                stamp = time.strftime("%H%M%S") + f"-{time.time_ns() % 1000000:06d}"
                (app["record"] / f"{stamp}-in.json").write_text(json.dumps(body, ensure_ascii=False, indent=1))
            body, refs = rewrite(body, app["mode"])
            drop_fields(body, app["drop_fields"])
            if app["thinking_display"]:
                thinking_display(body, app["thinking_display"])
            looped = break_loops(body.get("messages") or []) if app["break_loops"] else 0
            if looped:
                log.warning("loop: %d repeated tool results carry the reminder", looped)
            copies = drop_repeated_thinking(body.get("messages") or []) if app["drop_repeated_thinking"] else 0
            if copies:
                log.info("thinking: %d copies left out", copies)
            if app["place_system_turns"]:
                sysblocks = 0
                moved = place_system_turns(body, await served_model(app))
            else:
                sysblocks = 0 if app["mode"] == "off" else flatten_system_messages(body.get("messages") or [])
                moved = 0
            deferred = sum(1 for t in body.get("tools") or [] if isinstance(t, dict) and t.get("defer_loading"))
            log.info("messages: %d msgs, %d tools (%d deferred), %d tool_reference -> %s, %d system blocks -> text,"
                     " %d system turns -> user", len(body.get("messages") or []), len(body.get("tools") or []),
                     deferred, refs, app["mode"], sysblocks, moved)
            body_out = json.dumps(body, ensure_ascii=False).encode()
            tools = [t["name"] for t in body.get("tools") or [] if isinstance(t, dict) and t.get("name")]
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
    async with app["client"].request(request.method, app["upstream"] + path_qs, data=body_out,
                                     headers=headers) as up:
        resp = web.StreamResponse(status=up.status, headers={
            k: v for k, v in up.headers.items() if k.lower() not in HOP_HEADERS})
        await resp.prepare(request)
        plain_stream = up.content_type == "text/event-stream" and "content-encoding" not in up.headers
        repair = CallRepair(tools) if app["repair_calls"] and tools and plain_stream else None
        async for chunk in up.content.iter_any():
            part = repair.feed(chunk) if repair else chunk
            if part:
                await resp.write(part)
        if repair:
            await resp.write(repair.end())
            if repair.repaired:
                log.warning("calls: %d written as text passed on as tool calls", repair.repaired)
        await resp.write_eof()
        if up.status >= 400:
            log.warning("upstream %s %s -> %d", request.method, request.path, up.status)
        return resp


async def make_app(args):
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app["upstream"] = args.upstream.rstrip("/")
    app["mode"] = args.mode
    app["place_system_turns"] = args.place_system_turns
    app["thinking_display"] = args.thinking_display
    app["drop_fields"] = args.drop_field or []
    app["break_loops"] = args.break_loops
    app["served"] = [None, float("-inf")]
    app["repair_calls"] = args.repair_calls
    app["drop_repeated_thinking"] = args.drop_repeated_thinking
    app["record"] = Path(args.record) if args.record else None
    if app["record"]:
        app["record"].mkdir(parents=True, exist_ok=True)

    async def start(app):
        app["client"] = ClientSession(timeout=ClientTimeout(total=None, sock_read=3600), auto_decompress=False)

    async def stop(app):
        await app["client"].close()

    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    app.router.add_route("*", "/{tail:.*}", handle)
    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", default="http://127.0.0.1:8731")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8741)
    ap.add_argument("--mode", choices=("strip", "inline", "undefer", "off"), default="strip")
    ap.add_argument("--place-system-turns", action="store_true",
                    help="keep mid-conversation system messages for a model whose template takes them, else mark them as user text")
    ap.add_argument("--thinking-display", choices=("summarized", "omitted"),
                    help="rewrite thinking.display to this value (Crucible refuses Claude Code's `updates`)")
    ap.add_argument("--drop-field", action="append",
                    help="top-level request field to remove before the upstream sees it; repeatable")
    ap.add_argument("--break-loops", action="store_true",
                    help="tell the model when it makes the same call with the same result for the third time")
    ap.add_argument("--drop-repeated-thinking", action="store_true",
                    help="send a thinking block that repeats an earlier one word for word only once")
    ap.add_argument("--repair-calls", action="store_true",
                    help="pass on a call NemoChonk wrote as text, NAME<[ARGS]>{...}, as a tool call")
    ap.add_argument("--record", help="directory to write every /v1/messages request body into")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    web.run_app(make_app(args), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
