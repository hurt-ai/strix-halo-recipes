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

1. **Machine** — [BIOS, Ubuntu, kernel parameters and firmware](hardware/host/), with a check at the end.
2. **Model** — pick one from the table, go to its folder and follow its README.
3. **Client** — [Claude Code](claude-code/) on that model, with web search if you want it, or anything that speaks the OpenAI
   API.

## Engines and models

| Engine | Model | Memory | Writes | Reads | Taken |
|---|---|---|---|---|---|
| [gufo](https://github.com/gufo-org/gufo), open source | [NemoChonk Nano 95B-A7B](engines/gufo/nemochonk/), up to 1M tokens, vision, tools | ~85 GiB | 50–60 t/s, one talk | ~2200 t/s | December 2026 |
| [Halogen](https://github.com/peonist-ai/halogen-flash-server), free, not open source | [Qwen4 35B-A3B](engines/halogen/qwen4/), up to 1M tokens, vision, tools | ~79 GiB | 55–86 t/s, one or two talks | 3300–4000 t/s | December 2026 |

One large model at a time: each takes most of the 128 GB.

A recipe lives in `engines/<engine>/<model>/`: a new model is a folder beside the others, a new engine is a folder in
`engines/`. Every model folder holds the same things: the compose file, a download script with checksums, a check, and a
README with the settings and the traps to avoid.

## Hardware

| Folder | What it is | Who needs it |
|---|---|---|
| [hardware/host](hardware/host/) | BIOS (both branches), Ubuntu, kernel parameters, firmware, a check of the machine | everyone, first |
| [hardware/fan](hardware/fan/) | the fans by your own curve, and a page with the heat | the AXB35-02 board, both BIOS branches; optional |
| [hardware/fclk](hardware/fclk/) | holds the bus clock when the NPU works beside a GPU model on gufo | only with the NPU in use; on one of our machines since 23 December 2026 |

## Client

[claude-code](claude-code/) is one for all engines: the script and the proxy that put Claude Code on a local model, and a
search engine for its WebSearch.

## Before you open a port

These servers have no password. By default they listen on the machine itself; open them to your home network only.

## License

MIT. Every model has a license of its own; its recipe names it.
