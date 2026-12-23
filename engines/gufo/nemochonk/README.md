# NemoChonk Nano on gufo

NemoChonk-Nano-95B-A7B-Preview (Mistral 5 Nano) is a mixture of experts: 95 billion parameters, about 7 of them at work on
each token. A window of up to a million tokens, vision, tool calls. It runs on [gufo](https://github.com/gufo-org/gufo),
an open engine (MIT) for the Strix Halo GPU, and answers the OpenAI (`/v1/chat/completions`) and Anthropic
(`/v1/messages`) APIs. This setup serves two conversations at once.

| | Strix Halo 128 GB, December 2026 |
|---|---|
| reading a 24k-token prompt from scratch | ~2200 t/s, 11 s |
| reading a 590k-token conversation from scratch | ~1300 t/s, 7.5 min |
| going on with that conversation | usually 1–4 s, the history comes from the cache |
| writing, one conversation | 50–60 t/s |
| writing, two at once | 30–45 t/s each |

## What the machine needs

- **A machine that passes [hardware/host/check.sh](../../../hardware/host/).** Set it up there first.
- **128 GB.** About 61 GiB is taken after loading, and two conversations add up to ~23 GiB as they grow. Keep no other
  large model beside it.
- **Disk:** 60 GB for the weights, ~10 GB for the image, up to 150 GiB for the conversation cache (`CACHE_BYTES`). Keep
  the cache on an SSD.

## Install

**1. Settings and the cache folder.**

```bash
cp .env.example .env
../../../hardware/host/check.sh          # put its last line, VIDEO_GID and RENDER_GID, into .env
mkdir -p cache
id -u                         # not 1000? then: sudo chown 1000:1000 cache
```

The container works as user 1000 and must be able to write to `cache`. If you do not create the folder, docker creates it
as root, and conversations are not saved.

**2. Weights,** ~60 GB. If it breaks off, run it again: it goes on from where it stopped.

```bash
./download.sh ./models
```

Weights elsewhere? Put the path in `MODELS_DIR`. At the end every file must say `OK`. They come from
[unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF](https://huggingface.co/unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF),
revision `230bd636`: the model in two parts, a draft model that makes writing about 1.5 times faster, and vision.

**3. Start.**

```bash
docker compose up -d
curl -s localhost:8733/health
```

The first start downloads the engine (~3.2 GB) and builds the proxy. The model loads in about a minute; it is ready when
`docker logs -f gufo-nemochonk` shows `event=listening`. If it does not start, ask the engine itself what is wrong with
the driver, the permissions or the memory:

```bash
docker compose run --rm gufo gufo diagnose
```

**4. Check.** Our machines run these settings on our own build of gufo; the image pinned here has not been started by us yet.

```bash
python3 check.py http://localhost:8733 some-long-text.md
```

Expect a one-word answer, a call of `read_note`, and on a long text about 2000 t/s of prefill; on the next turn `cached`
is nearly the whole conversation.

## Connect

| Client | How |
|---|---|
| Claude Code | port 8731, through the proxy: [claude-code/](../../../claude-code/) |
| anything for the OpenAI API | `http://<machine>:8733/v1`, model `nemochonk-nano-95b-a7b-preview`, any key |

From another computer: set `BIND=0.0.0.0` in `.env` and run `docker compose up -d` again. The server has no password.

## Settings that matter

| Flag | Value | Why |
|---|---|---|
| `--sessions` | 2 | conversations served at once; the rest wait |
| `--context` | 1048576 | the limit of one conversation. Change it, and saved conversations are read again |
| `--speculative mtp` | Q8_0 draft | faster writing |
| `--cache-disk` | `./cache`, 150 GiB | conversations survive a restart |
| `--cache-ram-bytes` | off | conversations go straight to disk |
| `--stall-timeout-ms` | 120000 | hung for two minutes — the server exits and docker starts it again |
| `--max-request-bytes` | 64 MiB | the default 8 MiB is too small for a long talk with pictures |

## Traps

- **No more than three conversations.** With four long ones the cache falls behind the disk, and every turn reads the
  history again, for minutes.
- **The engine sometimes crashes** and is back in about half a minute. Claude Code repeats the request; if it does not,
  type "continue": the conversation is on disk.
- **The model can go in circles,** repeating a thought or a call. Interrupt it; if that does not help, start a new talk.
- **It overstates severity.** It finds real bugs in code but calls too many of them important, and its fixes need a check.
- **To update the engine,** put the new tag in `image`, start it and run `check.py` with a long text.

## Licenses

gufo is MIT. The model is under the Mistral 5 Ecosystem Open-Weight License: free for yourself and at work. You need an
agreement with Mistral if you sell access to the model as a service, or if your organization earns over a billion
dollars a year. The terms are on the [model card](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview).
