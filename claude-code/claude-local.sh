#!/bin/sh
# Claude Code on a model of your own. Usage: ./claude-local.sh <model> [claude arguments]
#   ./claude-local.sh nemochonk-nano-95b-a7b-preview
#   LOCAL_URL=http://<machine>:8731 ./claude-local.sh nemochonk-nano-95b-a7b-preview
[ $# -ge 1 ] || { echo "usage: $0 <model> [claude arguments]; models: curl -s ${LOCAL_URL:-http://localhost:8731}/v1/models" >&2; exit 2; }
M=$1; shift
export ANTHROPIC_BASE_URL="${LOCAL_URL:-http://localhost:8731}" ANTHROPIC_AUTH_TOKEN=local
unset ANTHROPIC_API_KEY
# Every alias leads to the one model there is: helpers and background tasks ask for haiku and sonnet.
export ANTHROPIC_MODEL="$M" ANTHROPIC_DEFAULT_OPUS_MODEL="$M" ANTHROPIC_DEFAULT_SONNET_MODEL="$M" ANTHROPIC_DEFAULT_HAIKU_MODEL="$M"
# A tool loaded in mid-conversation would make the server read the whole conversation again.
export ENABLE_TOOL_SEARCH=false
export CLAUDE_CODE_MAX_CONTEXT_TOKENS="${CONTEXT:-1048576}" CLAUDE_CODE_MAX_OUTPUT_TOKENS=32000
# While the server reads a long history it is silent; without these Claude Code cuts the connection.
export API_TIMEOUT_MS=3000000 API_FORCE_IDLE_TIMEOUT=0 CLAUDE_STREAM_IDLE_TIMEOUT_MS=1800000
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
exec claude "$@"
