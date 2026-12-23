#!/usr/bin/env bash
# Download the NemoChonk weights into MODELS_DIR, inside a container (nothing is installed on the
# host), then verify checksums against SHA256SUMS.
#
# Usage: ./download.sh [MODELS_DIR]
# ~60 GB in all. Re-run to resume. No account is needed; HF_TOKEN=... lifts Hugging Face rate limits.
set -euo pipefail

MODELS_DIR="${1:-${MODELS_DIR:-./models}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$MODELS_DIR"
MODELS_DIR="$(cd "$MODELS_DIR" && pwd)"   # docker -v needs an absolute path

docker run --rm -e HF_TOKEN -v "$MODELS_DIR":/out python:3.12-slim bash -c '
  pip install -q huggingface_hub &&
  hf download unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF \
    UD-Q4_K_XL/NemoChonk-Nano-95B-A7B-Preview-UD-Q4_K_XL-00001-of-00002.gguf \
    UD-Q4_K_XL/NemoChonk-Nano-95B-A7B-Preview-UD-Q4_K_XL-00002-of-00002.gguf \
    mtp-NemoChonk-Nano-95B-A7B-Preview-Q8_0.gguf \
    mmproj-BF16.gguf \
    --revision 230bd63684ec5070de38c6feecec8ce2767de429 \
    --local-dir /out'

cd "$MODELS_DIR"
sha256sum -c "$HERE/SHA256SUMS"
