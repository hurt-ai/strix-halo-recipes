#!/usr/bin/env bash
# Download Qwen4 for Halogen into MODELS_DIR, inside a container (nothing is installed on the
# host), then verify checksums against SHA256SUMS.
#
# Usage: ./download.sh [MODELS_DIR]
# ~41 GB in all. Re-run to resume. No account is needed; HF_TOKEN=... lifts Hugging Face rate limits.
set -euo pipefail

MODELS_DIR="${1:-${MODELS_DIR:-./models}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$MODELS_DIR"
MODELS_DIR="$(cd "$MODELS_DIR" && pwd)"   # docker -v needs an absolute path

docker run --rm -e HF_TOKEN -v "$MODELS_DIR":/out python:3.12-slim bash -c '
  pip install -q huggingface_hub &&
  hf download peonist-ai/halogen-qwen4-35b-a3b-ht4 \
    qwen4-35b-a3b-ht4.hgn \
    qwen4-35b-a3b-ht4-ngram.hgn \
    qwen4-35b-a3b-drafter-v2.hgn \
    qwen4-35b-a3b-dflash2-mixed.hgn \
    qwen4-35b-a3b-vision.hgn \
    tokenizer/chat_template.jinja tokenizer/generation_config.json tokenizer/merges.txt \
    tokenizer/tokenizer.json tokenizer/tokenizer_config.json tokenizer/vocab.json \
    --revision 838adfc6ccda3718b028f827de1b190818eecf64 \
    --local-dir /out'

cd "$MODELS_DIR"
sha256sum -c "$HERE/SHA256SUMS"
