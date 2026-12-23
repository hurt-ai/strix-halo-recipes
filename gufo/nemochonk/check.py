"""Smoke test and speed probe for a running NemoChonk server: short answer, tool call, long prompt, grown turn.

Usage: python3 check.py [http://host:8733] [file-with-long-text]
Without a long-text file the long cases are skipped.
"""
import json, sys, time, urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8733"
MODEL = "nemochonk-nano-95b-a7b-preview"


def call(msgs, **kw):
    body = {"model": MODEL, "messages": msgs, "max_tokens": kw.pop("max_tokens", 1500), "temperature": 0, **kw}
    t = time.time()
    req = urllib.request.Request(BASE + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=900))
    m, tm = d["choices"][0]["message"], d.get("timings", {})
    return (f"{time.time() - t:.1f}s prompt={tm.get('prompt_n')} cached={tm.get('cache_n')} "
            f"prefill={tm.get('prompt_per_second', 0):.0f}t/s decode={tm.get('predicted_per_second', 0):.0f}t/s "
            f"| {(m.get('content') or '')[:60]!r} {m.get('tool_calls') or ''}")


print("short ", call([{"role": "user", "content": "The capital of Latvia? One word."}]))
tools = [{"type": "function", "function": {"name": "read_note", "description": "read note",
          "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]
print("tool  ", call([{"role": "user", "content": "Read the note plan.md"}], tools=tools))
if len(sys.argv) > 2:
    doc = open(sys.argv[2], encoding="utf-8").read()[:60000]
    q = [{"role": "user", "content": doc + "\n\nWhat is this text about? One line."}]
    print("long  ", call(q, max_tokens=2000))
    g = q + [{"role": "assistant", "content": "—"}, {"role": "user", "content": "And its main point? One line."}]
    print("grown ", call(g, max_tokens=2000))
