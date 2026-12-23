# Claude Code on a local model

```bash
./claude-local.sh nemochonk-nano-95b-a7b-preview                                  # on the same machine
LOCAL_URL=http://<machine>:8731 ./claude-local.sh nemochonk-nano-95b-a7b-preview  # from another computer
```

The script sets the address, the model and the timeouts, and starts `claude`. Your usual Claude Code settings stay as
they are. Arguments after the model go to `claude`; `CONTEXT=262144` in front lowers the window.

## Why there is a proxy

With NemoChonk, Claude Code speaks to port 8731, the proxy, which the compose file starts beside the server. Do not point
it at gufo directly. Halogen understands Claude Code by itself: there port 8731 is the server, and there is no proxy. What the proxy does depends on its flags; the model's compose file sets the ones it needs.

| Flag | What it does | Who needs it |
|---|---|---|
| `--mode off` | passes the tools on as they are; without it the proxy rewrites deferred tools as text | NemoChonk |
| `--search-url` | runs Claude Code's `WebSearch` through a SearXNG at this address | NemoChonk |
| `--place-system-turns` | keeps the notes Claude Code puts in mid-conversation apart from your words | NemoChonk |
| `--repair-calls` | a tool call the model wrote as plain text (`Skill<[ARGS]>{…}`) becomes a real call | NemoChonk |

Everything else passes unchanged.

## What to expect

- The first request is slow: the model reads the tools and the system prompt. After that the history comes from the cache.
- Each MCP server adds its tools to that first read. Start with few: `--strict-mcp-config` starts Claude Code without them.
- `WebSearch` needs a search engine of your own. With NemoChonk uncomment `COMPOSE_PROFILES` and `SEARCH_URL` in `.env` and
  run `docker compose up -d`: a SearXNG starts beside the model, and the proxy asks it. Your queries go from your address to
  the engines SearXNG uses. With Halogen give the address of a SearXNG to `HALOGEN_WEB_SEARCH_URL` in its compose file.
  Without a search engine every `WebSearch` fails.
- The `auto` permission mode does not work on a local model. Approve actions yourself or write rules in `settings.json`.
