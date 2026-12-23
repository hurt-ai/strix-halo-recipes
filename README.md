# Strix Halo recipes

How we run local models on AMD Strix Halo (Ryzen AI Max+ 395, 128 GB): from the BIOS to Claude Code working on a model
of your own. The settings come from our own machines, and the numbers are ours, with the date we took them. Where a
recipe has not been run from its folder yet, it says so.

## Start here

On the Strix Halo machine:

```bash
git clone https://github.com/hurt-ai/strix-halo-recipes
cd strix-halo-recipes
```

1. **Machine** — [BIOS, Ubuntu, kernel parameters and firmware](host/), with a check at the end.
2. **Model** — pick one from the table, go to its folder and follow its README.
3. **Client** — [Claude Code](claude-code/) on that model, with web search if you want it, or anything that speaks the OpenAI
   API.
4. **Fans**, if you like — [your own curve](fan/), only on the AXB35-02 board.

## Models

| Recipe | Model | Memory | Writes | Reads | Taken |
|---|---|---|---|---|---|
| [gufo/nemochonk](gufo/nemochonk/) | NemoChonk Nano 95B-A7B, up to 1M tokens, vision, tools | ~85 GiB | 50–60 t/s, one talk | ~2200 t/s | December 2026 |
| [halogen/qwen4](halogen/qwen4/) | Qwen4 35B-A3B, up to 1M tokens, vision, tools | ~79 GiB | 55–86 t/s, one or two talks | 3300–4000 t/s | December 2026 |

One large model at a time: each takes most of the 128 GB.

## What is in the folders

| Folder | What it is | State |
|---|---|---|
| `host/` | BIOS (both branches), Ubuntu, kernel parameters, firmware, a check of the machine | ready |
| `gufo/` | models on [gufo](https://github.com/gufo-org/gufo), an open engine for Strix Halo | NemoChonk is ready |
| `halogen/` | models on [Halogen](https://github.com/peonist-ai/halogen-flash-server), a free server for Strix Halo, not open source | Qwen4 is ready |
| `claude-code/` | the script and the proxy that put Claude Code on a local model, and a search engine for its WebSearch | ready |
| `fclk/` | holds the bus clock when the NPU works beside a GPU model on gufo; without the NPU you do not need it | on one of our machines since 23 December 2026 |
| `fan/` | the fans by your own curve, and a page with the heat | ready for the AXB35-02 board, both BIOS branches |

Every model folder holds the same things: the compose file, a download script with checksums, a check, and a README
with the settings and the traps to avoid.

## Before you open a port

These servers have no password. By default they listen on the machine itself; open them to your home network only.

## License

MIT. Every model has a license of its own; its recipe names it.
