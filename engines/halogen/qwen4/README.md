# Qwen4 on Halogen

Qwen4-35B-A3B is a mixture of experts: 35 billion parameters, about 3 of them at work on each token. A window of up to a
million tokens, vision, tool calls. It runs on [Halogen](https://github.com/peonist-ai/halogen-flash-server), a server for the
Strix Halo GPU, and answers the OpenAI (`/v1/chat/completions`) and Anthropic (`/v1/messages`) APIs. This setup serves two
conversations at once.

It writes and reads faster than [NemoChonk](../../gufo/nemochonk/) and takes less disk. NemoChonk was the more careful of the
two on the one long task we gave to both. We ran these settings for our agents until December 2026; this folder is written
from them and has not been started as a folder yet, so do step 4.

| | Strix Halo 128 GB, Halogen 0.23.11, work of our coding agents, December 2026 |
|---|---|
| reading a 55k-token prompt from scratch | ~4000 t/s, 13 s |
| reading a 730k-token conversation from scratch | ~3300 t/s, under 4 min |
| going on with a long conversation | under a second for a few hundred new tokens |
| writing, conversation up to 50k tokens | 86 t/s (most answers 57–98) |
| writing, conversation over 200k tokens | 55 t/s (most answers 44–115) |

The writing speed is for answers of 300 tokens and more, with one or two conversations at work.

## What the machine needs

- **A machine that passes [hardware/host/check.sh](../../../hardware/host/).** Set it up there first.
- **128 GB.** The server takes about 79 GiB at the start and reads a 19 GiB table through the file cache. Keep no other large
  model beside it: stop the other recipe first.
- **Disk:** 41 GB for the weights, ~8 GB for the image, up to 150 GiB for the conversation cache (`CACHE_GIB`). Keep both on
  an SSD: the table is read all the time.

## Install

**1. Settings.**

```bash
cp .env.example .env
../../../hardware/host/check.sh          # put its last line, VIDEO_GID and RENDER_GID, into .env
```

**2. Weights,** 41 GB. If it breaks off, run it again: it goes on from where it stopped.

```bash
./download.sh ./models
```

Weights elsewhere? Put the path in `MODELS_DIR`. At the end every file must say `OK`. They come from
[peonist-ai/halogen-qwen4-35b-a3b-ht4](https://huggingface.co/peonist-ai/halogen-qwen4-35b-a3b-ht4), revision `838adfc6`: the
model, its lookup table, two draft models that make writing faster, vision, and the tokenizer.

**3. Start.**

```bash
docker compose up -d
docker logs -f halogen-qwen4
```

It is ready when the log says `serve_api: version 0.23.11`. The first start reads the weights from disk, which takes longer
than the next ones.

**4. Check.**

```bash
python3 check.py http://localhost:8731 some-long-text.md
```

Expect a one-word answer, a call of `read_note`, and on a long text thousands of t/s of prefill; on the next turn `cached` is
nearly the whole conversation.

## Connect

| Client | How |
|---|---|
| Claude Code | `../../../claude-code/claude-local.sh halogen-qwen4-35b-a3b`; Halogen needs no proxy |
| anything for the OpenAI API | `http://<machine>:8731/v1`, model `halogen-qwen4-35b-a3b`, any key |

From another computer: set `BIND=0.0.0.0` in `.env` and run `docker compose up -d` again. The server has no password.

## Settings that matter

| Setting | Value | Why |
|---|---|---|
| `HALOGEN_KV_SLOTS` | 2 | conversations served at once; the rest wait |
| `HALOGEN_CTX` | 1048576 | the limit of one conversation |
| `HALOGEN_KV_POOL_POSITIONS` | 2150000 | room for two full conversations; most of the memory goes here |
| `HALOGEN_WEIGHTS_LOCK` | 1 | the weights stay in memory while the table goes through the file cache |
| `HALOGEN_CACHE_DIR`, `CACHE_GIB` | `./cache`, 150 GiB | conversations survive a restart |
| `HALOGEN_CACHE_PRUNE_OLD` | 1 | another version or other settings cannot use the old cache; it is removed at the start |
| `HALOGEN_TEMPERATURE`, `TOP_P`, `TOP_K` | 1.0, 0.95, 20 | the values of the model card; without sampling the model goes in circles in long talks |
| `HALOGEN_THINK_PRESENCE_PENALTY` | 1.5 | fewer loops while it thinks |

## With the NPU

This recipe leaves the NPU off. To run small models on it beside this one, read [the machine](../../../hardware/host/) page
first and let Halogen hold the bus clock: add `/sys:/host/sys` to `volumes`.

## Traps

- **Short of memory, the machine freezes for minutes instead of failing.** Do not raise the pool, and stop other models first.
- **The model can still go in circles.** Interrupt it; if that does not help, start a new talk.
- **To update Halogen,** put the new version in `image`, read its changelog, start it and run `check.py` with a long text. The
  first turn of every old conversation is then read again.

## Licenses

The model is Apache 2.0. Halogen is not open source: the image is free to use, at work too, under the
[Peonist license](https://github.com/peonist-ai/halogen-flash-server/blob/main/LICENSE.md).
