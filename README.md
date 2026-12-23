# Strix Halo recipes

How we run local models on AMD Strix Halo (Ryzen AI Max+ 395, 128 GB): from the BIOS to Claude Code working on a model
of your own. Every recipe here runs on our machines, and the numbers are ours, with the date we took them.

## Start here

1. **Machine** — [BIOS, Ubuntu, kernel parameters and firmware](host/), with a check at the end.
2. **Model** — pick one from the table, go to its folder and follow its README.
3. **Client** — [Claude Code](claude-code/) on that model, or anything that speaks the OpenAI API.

## Models

| Recipe | Model | Memory | Writes, one talk | Reads | Taken |
|---|---|---|---|---|---|
| [gufo/nemochonk](gufo/nemochonk/) | NemoChonk Nano 95B-A7B, up to 1M tokens, vision, tools | ~85 GiB | 50–60 t/s | ~2200 t/s | December 2026 |

One large model at a time: each takes most of the 128 GB.

## What is in the folders

| Folder | What it is | State |
|---|---|---|
| `host/` | BIOS, Ubuntu, kernel parameters, firmware, a check of the machine | ready |
| `gufo/` | models on [gufo](https://github.com/gufo-org/gufo), an open engine for Strix Halo | NemoChonk is ready |
| `halogen/` | models on Halogen | in progress |
| `claude-code/` | the proxy and the script that put Claude Code on a local model | ready |
| `fan/` | quiet fans by your own curve | in progress |

Every model folder holds the same things: the compose file, a download script with checksums, a check, and a README
with the settings and the traps to avoid.

## Before you open a port

These servers have no password. By default they listen on the machine itself; open them to your home network only.

## License

MIT. Every model has a license of its own; its recipe names it.
