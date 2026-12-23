# Claude Code on a local model

```bash
./claude-local.sh nemochonk-nano-95b-a7b-preview                                  # on the same machine
LOCAL_URL=http://<machine>:8731 ./claude-local.sh nemochonk-nano-95b-a7b-preview  # from another computer
```

The script sets the address, the model and the timeouts, and starts `claude`. Your usual Claude Code settings stay as
they are. Arguments after the model go to `claude`; `CONTEXT=262144` in front lowers the window.

## Why there is a proxy

Claude Code speaks to port 8731, the proxy, which the compose file of the model starts beside the server. Do not point it
at the server directly. What the proxy does depends on its flags; the model's compose file sets the ones it needs.

| Flag | What it does | Who needs it |
|---|---|---|
| `--place-system-turns` | keeps the notes Claude Code puts in mid-conversation apart from your words | NemoChonk |
| `--repair-calls` | a tool call the model wrote as plain text (`Skill<[ARGS]>{…}`) becomes a real call | NemoChonk |
| `--mode strip` | a server that refuses deferred tools gets them as text | Halogen that refuses `tool_reference` blocks |

Everything else passes unchanged.

## What to expect

- The first request is slow: the model reads the tools and the system prompt. After that the history comes from the cache.
- Each MCP server adds its tools to that first read. Start with few: `--strict-mcp-config` starts Claude Code without them.
- The built-in `WebSearch` does not work here; connect a search MCP server instead.
- The `auto` permission mode does not work on a local model. Approve actions yourself or write rules in `settings.json`.
