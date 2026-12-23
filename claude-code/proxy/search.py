"""Anthropic's server-side web search, done here: the model asks, SearXNG answers, the client gets search blocks.

The shape of the loop follows the Messages layer of Halogen 0.23 (peonist-ai/halogen-flash-server). Nothing in
this module touches the network: `SearchTalk` says what to send next and reads what came back.
"""
import base64
import json
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from calls import call_in_text

DEFAULT_USES, EXTRA_PASSES = 5, 2
QUERY_CHARS, TITLE_CHARS, SNIPPET_CHARS, RESULTS = 400, 200, 500, 8

ERROR_TEXT = {
    "invalid_tool_input": "The search query was empty. Give a query, or answer with what you have.",
    "query_too_long": f"The search query is longer than {QUERY_CHARS} characters. Use a shorter one.",
    "max_uses_exceeded": "No more searches are allowed in this request. Answer with what you have.",
    "too_many_requests": "The search service is refusing requests for now. Say that the search was not available.",
    "unavailable": "The search service did not answer. Say that the search was not available.",
}


def is_search_tool(tool):
    return isinstance(tool, dict) and str(tool.get("type") or "").startswith("web_search_")


def search_tool(tools):
    return next((t for t in tools or [] if is_search_tool(t)), None)


def as_custom_tool(tool):
    return {"name": tool.get("name") or "web_search",
            "description": "Search the web. Returns numbered results with title, URL, date and snippet.",
            "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}


def _host(domain):
    return domain.strip().lower().split("://", 1)[-1].split("/", 1)[0]


def _within(url, domains):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == _host(d) or host.endswith("." + _host(d)) for d in domains)


def searxng_query(query, allowed, blocked):
    """The query with the domain filters written as the search engines read them."""
    only = " (" + " OR ".join("site:" + _host(d) for d in allowed) + ")" if allowed else ""
    return query + only + "".join(" -site:" + _host(d) for d in blocked)


def read_results(data, allowed, blocked):
    """(results, error code) from SearXNG's JSON; engines do not always honour `site:`, so domains are checked here."""
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return [], "unavailable"
    found = []
    for item in data["results"]:
        url = item.get("url") if isinstance(item, dict) else None
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            continue
        if allowed and not _within(url, allowed) or _within(url, blocked):
            continue
        found.append({"title": str(item.get("title") or url)[:TITLE_CHARS], "url": url,
                      "snippet": str(item.get("content") or "")[:SNIPPET_CHARS], "date": item.get("publishedDate") or None})
    if not found and data.get("unresponsive_engines"):
        return [], "unavailable"
    return found[:RESULTS], None


def results_text(results):
    """The results as the model reads them."""
    return "\n\n".join("\n".join(filter(None, [f"[{n}] {r['title']}", r["url"], r["date"], r["snippet"]]))
                       for n, r in enumerate(results, 1)) or "No results."


def result_block(use_id, results, error=None):
    """The block the client gets; `encrypted_content` carries the snippet, so a later turn can give it back."""
    content = {"type": "web_search_tool_result_error", "error_code": error} if error else [
        {"type": "web_search_result", "title": r["title"], "url": r["url"], "page_age": r["date"],
         "encrypted_content": base64.b64encode(json.dumps(r).encode()).decode()} for r in results]
    return {"type": "web_search_tool_result", "tool_use_id": use_id, "content": content}


def _past_result(item):
    try:
        kept = json.loads(base64.b64decode(item.get("encrypted_content") or "", validate=True))
        return {k: kept[k] for k in ("title", "url", "snippet", "date")}
    except (ValueError, LookupError, TypeError):
        return {"title": item.get("title") or "", "url": item.get("url") or "", "snippet": "", "date": item.get("page_age")}


def past_result_text(block):
    """A past result as the model reads it; what a tool other than the search returned goes as its JSON."""
    content = block.get("content")
    if block.get("type") != "web_search_tool_result":
        return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    if isinstance(content, dict):
        return ERROR_TEXT.get(content.get("error_code"), ERROR_TEXT["unavailable"])
    return results_text([_past_result(i) for i in content or [] if isinstance(i, dict)])


def _past_result_failed(block):
    content = block.get("content")
    return bool(block.get("is_error")) or isinstance(content, dict) and str(content.get("type")).endswith("_error")


def past_searches_to_calls(messages):
    """Rewrite the searches and other server-side calls of earlier turns as ordinary ones: gufo knows no such blocks."""
    out = []
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, list):
            out.append(message)
            continue
        part = []
        for block in content:
            kind = str(block.get("type")) if isinstance(block, dict) else ""
            if kind in ("server_tool_use", "mcp_tool_use"):
                part.append({"type": "tool_use", "id": block.get("id"), "name": block.get("name"),
                             "input": block.get("input") or {}})
            elif kind.endswith("_tool_result"):
                if part:
                    out.append({**message, "content": part})
                    part = []
                result = {"type": "tool_result", "tool_use_id": block.get("tool_use_id"),
                          "is_error": _past_result_failed(block), "content": past_result_text(block)}
                if out and out[-1].get("role") == "user" and isinstance(out[-1].get("content"), list):
                    out[-1]["content"].append(result)
                else:
                    out.append({"role": "user", "content": [result]})
            else:
                part.append(block)
        if part or not content:
            out.append({**message, "content": part})
    messages[:] = out


@dataclass(frozen=True)
class Search:
    """A search the model asked for, still to be run."""
    query: str
    call_id: str


class SearchTalk:
    """One client request answered over several passes of the model.

    `request()` is the body of the next pass. `read(reply)` turns its answer into blocks for the client and
    `Search` steps, in order; every `Search` is closed by `found()`. The talk is over once `stop_reason` is set.
    With `repair` a call of a declared tool written as text counts as that call.
    """

    def __init__(self, body, repair=False):
        tool = search_tool(body["tools"])
        self.name = tool.get("name") or "web_search"
        uses = tool.get("max_uses")
        self.max_uses = uses if isinstance(uses, int) else DEFAULT_USES
        self.allowed, self.blocked = tool.get("allowed_domains") or [], tool.get("blocked_domains") or []
        self.body = {**body, "stream": False, "messages": list(body.get("messages") or []),
                     "tools": [as_custom_tool(t) if is_search_tool(t) else t for t in body["tools"]]}
        self.repaired_tools = [t.get("name") for t in body["tools"]] if repair else []
        self.budget = body.get("max_tokens")
        self.passes, self.ran, self.results = 0, 0, []
        self.stop_reason = self.stop_sequence = None
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0, "server_tool_use": {"web_search_requests": 0}}

    def search(self, query, call_id):
        return Search(query, call_id)

    def request(self):
        if self.results:
            self.body["messages"].append({"role": "user", "content": self.results})
            self.results = []
        if isinstance(self.budget, int):
            self.body["max_tokens"] = max(1, self.budget - self.usage["output_tokens"])
        return self.body

    def read(self, reply):
        self.passes += 1
        for key, value in (reply.get("usage") or {}).items():
            if key in self.usage and isinstance(value, int):
                self.usage[key] += value
        content = [self._call_written_as_text(b) for b in reply.get("content") or [] if isinstance(b, dict)]
        calls = [b for b in content if b.get("type") == "tool_use"]
        searches = [b for b in calls if b.get("name") == self.name]
        stop, self.stop_sequence = reply.get("stop_reason"), reply.get("stop_sequence")
        cut = stop == "max_tokens" or self.passes > self.max_uses + EXTRA_PASSES
        if not searches or cut:
            ended = "tool_use" if len(calls) > len(searches) else "end_turn"
            self.stop_reason = ended if stop in ("tool_use", "end_turn", None) else stop
            return [b for b in content if b not in searches]
        if len(calls) > len(searches):
            self.stop_reason = "tool_use"
        elif isinstance(self.budget, int) and self.usage["output_tokens"] >= self.budget:
            self.stop_reason = "max_tokens"
        self.body["messages"].append({"role": "assistant", "content": content})
        choice = self.body.get("tool_choice") or {}
        if choice.get("type") == "any" or choice.get("name") == self.name:
            self.body["tool_choice"] = {"type": "auto"}
        return [self._step(b) if b in searches else b for b in content]

    def refusal(self, step):
        """The error code of a search that must not be run, else None."""
        if self.ran >= self.max_uses:
            return "max_uses_exceeded"
        if not step.query:
            return "invalid_tool_input"
        return "query_too_long" if len(step.query) > QUERY_CHARS else None

    def found(self, step, results, error):
        """Close a search: the model will read the results, the client gets the returned blocks."""
        if self.refusal(step) is None:
            self.ran += 1
            self.usage["server_tool_use"]["web_search_requests"] = self.ran
        self.results.append({"type": "tool_result", "tool_use_id": step.call_id, "is_error": bool(error),
                             "content": ERROR_TEXT[error] if error else results_text(results)})
        use_id = "srvtoolu_" + uuid.uuid4().hex[:24]
        return [{"type": "server_tool_use", "id": use_id, "name": self.name, "input": {"query": step.query}},
                result_block(use_id, results, error)]

    def _step(self, call):
        given = call.get("input")
        query = given.get("query") if isinstance(given, dict) else None
        return self.search(query.strip() if isinstance(query, str) else "", call.get("id"))

    def _call_written_as_text(self, block):
        call = call_in_text(block.get("text") or "", self.repaired_tools) if block.get("type") == "text" else None
        if call is None:
            return block
        return {"type": "tool_use", "id": f"call_{uuid.uuid4().hex[:20]}", "name": call[0], "input": json.loads(call[1])}
