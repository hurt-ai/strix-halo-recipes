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

With `--search-url` the proxy runs Anthropic's web search tool itself: the model asks, SearXNG answers
(search.py). Other server-side tools are left out of the request, gufo answers 400 to them. Without the flag
server-side tools go through as they came: the upstream may run them itself.

Every other path is passed through. Responses are streamed back as they arrive.

Run: uv run --with aiohttp server.py --upstream http://host:8731 --port 8741 [--mode inline]
"""
import argparse
import asyncio
import json
import logging
import time
import uuid
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, web

from calls import CallRepair
from events import PING, block_events, sse
from model import next_ask
from search import Search, SearchTalk, is_search_tool, past_searches_to_calls, read_results, search_tool, searxng_query
from tools import drop_server_tools, rewrite
from turns import (break_loops, drop_fields, drop_repeated_thinking, flatten_system_messages, place_system_turns,
                   thinking_display)

HOP_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "keep-alive",
               "content-encoding"}
PING_S = 5

log = logging.getLogger("server")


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


class Refused(Exception):
    """The upstream answered a pass of the search with an error."""

    def __init__(self, status, body):
        super().__init__(status)
        self.status, self.body = status, body


async def ask_searxng(app, query, allowed, blocked):
    params = {"q": searxng_query(query, allowed, blocked), "format": "json"}
    try:
        async with app["client"].get(app["search_url"] + "/search", params=params, timeout=ClientTimeout(total=15),
                                     headers={"Accept-Encoding": "identity"}) as up:
            if up.status != 200:
                return [], "too_many_requests" if up.status == 429 else "unavailable"
            return read_results(await up.json(content_type=None), allowed, blocked)
    except (ClientError, TimeoutError, ValueError) as exc:
        log.warning("search: SearXNG did not answer: %r", exc)
        return [], "unavailable"


async def search_blocks(app, talk, url, headers):
    """The content blocks of the answer, as they come."""
    while talk.stop_reason is None:
        async with app["client"].post(url, json=talk.request(), headers=headers) as up:
            raw = await up.read()
            if up.status != 200:
                raise Refused(up.status, raw)
        for step in talk.read(json.loads(raw)):
            if not isinstance(step, Search):
                yield step
                continue
            results, error = [], talk.refusal(step)
            if error is None:
                results, error = await ask_searxng(app, step.query, talk.allowed, talk.blocked)
            log.info("search: %s", error or f"{len(results)} results")
            for block in talk.found(step, results, error):
                yield block


def error_event(exc):
    """The error of a broken search in Anthropic's form; the upstream's own words when it gave them."""
    try:
        return {"type": "error", "error": json.loads(exc.body)["error"]}
    except (AttributeError, ValueError, LookupError, TypeError):
        return {"type": "error", "error": {"type": "api_error", "message": f"the model server failed: {exc!r}"}}


async def answer_search(request, body, headers):
    """Answer a request that carries Anthropic's web search tool."""
    app, talk = request.app, SearchTalk(body, repair=request.app["repair_calls"])
    headers = {k: v for k, v in headers.items() if k.lower() not in ("accept", "accept-encoding", "content-type")}
    headers.update({"Accept": "application/json", "Accept-Encoding": "identity"})
    blocks = search_blocks(app, talk, app["upstream"] + request.rel_url.path_qs, headers)
    message = {"id": f"msg_{uuid.uuid4().hex[:24]}", "type": "message", "role": "assistant", "model": body.get("model"),
               "content": [], "stop_reason": None, "stop_sequence": None, "usage": talk.usage}
    if not body.get("stream"):
        try:
            message["content"] = [b async for b in blocks]
        except (Refused, ClientError, TimeoutError, ValueError) as exc:
            log.warning("search: the model server failed: %r", exc)
            return web.json_response(error_event(exc), status=getattr(exc, "status", 502))
        return web.json_response({**message, "stop_reason": talk.stop_reason, "stop_sequence": talk.stop_sequence})
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
    await resp.prepare(request)
    await resp.write(sse({"type": "message_start", "message": message}))
    index, step = 0, None
    try:
        while True:
            step = asyncio.ensure_future(anext(blocks, None))
            while not (await asyncio.wait({step}, timeout=PING_S))[0]:
                await resp.write(PING)
            try:
                block = step.result()
            except (Refused, ClientError, TimeoutError, ValueError) as exc:
                log.warning("search: the model server failed: %r", exc)
                await resp.write(sse(error_event(exc)))
                return resp
            if block is None:
                break
            await resp.write(block_events(index, block))
            index += 1
        await resp.write(sse({"type": "message_delta", "usage": talk.usage,
                              "delta": {"stop_reason": talk.stop_reason, "stop_sequence": talk.stop_sequence}}))
        await resp.write(sse({"type": "message_stop"}))
        return resp
    finally:
        if step:
            step.cancel()


async def handle(request):
    app = request.app
    raw = await request.read()
    path_qs = request.rel_url.path_qs
    body_out, tools, search = raw, [], None
    if request.method == "POST" and request.path == "/v1/messages" and raw:
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if isinstance(body, dict):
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
            if app["search_url"]:
                past_searches_to_calls(body.get("messages") or [])
                dropped = drop_server_tools(body, kept=is_search_tool)
                if dropped:
                    log.info("tools: left out, only Anthropic runs them: %s", ", ".join(dropped))
                search = search_tool(body.get("tools"))
            deferred = sum(1 for t in body.get("tools") or [] if isinstance(t, dict) and t.get("defer_loading"))
            log.info("messages: %d msgs, %d tools (%d deferred), %d tool_reference -> %s, %d system blocks -> text,"
                     " %d system turns -> user", len(body.get("messages") or []), len(body.get("tools") or []),
                     deferred, refs, app["mode"], sysblocks, moved)
            body_out = json.dumps(body, ensure_ascii=False).encode()
            tools = [t["name"] for t in body.get("tools") or [] if isinstance(t, dict) and t.get("name")]
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
    if search:
        return await answer_search(request, body, headers)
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
    app["search_url"] = (args.search_url or "").rstrip("/")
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
    ap.add_argument("--search-url", help="SearXNG that answers Anthropic's web search tool, http://host:port")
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
