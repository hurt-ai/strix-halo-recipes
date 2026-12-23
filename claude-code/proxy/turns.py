"""The messages of a conversation in the form the served model reads."""
import json

from model import TAKES_SYSTEM_TURNS
from tools import apply_tool_change, tool_change_text


def flatten_system_messages(messages):
    """Turn every non-text block of a mid-conversation system message into a text block.

    Returns how many blocks were rewritten. Text blocks keep their fields (cache_control included);
    a block of an unknown type becomes its JSON, so nothing the client sent is silently lost.
    """
    rewritten = 0
    for msg in messages:
        if msg.get("role") != "system" or not isinstance(msg.get("content"), list):
            continue
        parts = []
        for block in msg["content"]:
            if not isinstance(block, dict) or block.get("type") == "text":
                parts.append(block)
                continue
            if block.get("type") in ("tool_addition", "tool_removal"):
                text = tool_change_text(block)
            else:
                text = json.dumps(block, ensure_ascii=False)
            parts.append({"type": "text", "text": text})
            rewritten += 1
        msg["content"] = parts
    return rewritten


def system_turn_blocks(msg, body):
    """The text blocks of a system message; its tool changes go into `body["tools"]`."""
    content = msg.get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])
    if body is None:
        return blocks
    changes = [b for b in blocks if isinstance(b, dict) and b.get("type") in ("tool_addition", "tool_removal")]
    for block in changes:
        apply_tool_change(block, body)
    return [b for b in blocks if b not in changes]


def marked(block):
    """A system text block as Claude Code marks one inside user text, so it is not read as the person's words."""
    if not isinstance(block, dict) or block.get("type") != "text":
        return block
    return {**block, "text": f"<system-reminder>\n{block.get('text', '')}\n</system-reminder>"}


def system_turns_to_user(messages, body=None):
    """Move every system message after the first turn into marked user text: Qwen templates allow one leading system turn.

    Its text joins the user message right before it, or becomes a user message of its own after an assistant turn.
    Returns how many messages moved.
    """
    moved, out, seen_turn = 0, [], False
    for msg in messages:
        if msg.get("role") != "system":
            seen_turn = True
            out.append(msg)
            continue
        if not seen_turn:
            out.append(msg)
            continue
        moved += 1
        blocks = [marked(b) for b in system_turn_blocks(msg, body)]
        if not blocks:
            continue
        if out and out[-1].get("role") == "user":
            prev = out[-1]
            if isinstance(prev.get("content"), str):
                prev["content"] = [{"type": "text", "text": prev["content"]}]
            prev["content"].extend(blocks)
        else:
            out.append({"role": "user", "content": blocks})
    messages[:] = out
    return moved


def keep_system_turns(messages, body):
    """Leave system messages where they stand, without their tool changes; an emptied one is dropped. Returns 0 moved."""
    out = []
    for msg in messages:
        if msg.get("role") == "system":
            msg = {**msg, "content": system_turn_blocks(msg, body)}
            if not msg["content"]:
                continue
        out.append(msg)
    messages[:] = out
    return 0


def place_system_turns(body, model):
    """Give the mid-conversation system messages the form the served `model` reads. Returns how many became user text."""
    messages = body.get("messages") or []
    if any(name in (model or "").lower() for name in TAKES_SYSTEM_TURNS):
        return keep_system_turns(messages, body)
    return system_turns_to_user(messages, body)


def thinking_display(body, display):
    """Set `thinking.display` to `display`: Crucible takes only `summarized` or `omitted`, Claude Code sends `updates`."""
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and "display" in thinking:
        thinking["display"] = display


def drop_fields(body, names):
    """Remove top-level request fields the upstream refuses (Crucible: `context_management`)."""
    for name in names:
        body.pop(name, None)


LOOP_REMINDER = ("[harness] You have already made this exact call at least twice and got this exact result. "
                 "Repeating it will not change anything. State what the result means, then do something different.")

LOOP_WINDOW, LOOP_REPEATS = 12, 3


def break_loops(messages):
    """Append a reminder to a tool result that is the third of its kind among the last calls.

    Same tool, same input, same result. It depends on the messages alone, so the history is rewritten
    the same way on every turn and the server's prefix cache holds.
    """
    calls, recent, marked = {}, [], 0
    for message in messages:
        content = message.get("content")
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                calls[block.get("id")] = (block.get("name"), json.dumps(block.get("input"), sort_keys=True))
            elif block.get("type") == "tool_result":
                result = block.get("content")
                seen = (calls.get(block.get("tool_use_id")), json.dumps(result, sort_keys=True))
                recent = (recent + [seen])[-LOOP_WINDOW:]
                if recent.count(seen) >= LOOP_REPEATS:
                    text = [{"type": "text", "text": result}] if isinstance(result, str) else list(result or [])
                    block["content"] = text + [{"type": "text", "text": LOOP_REMINDER}]
                    marked += 1
    return marked


def drop_repeated_thinking(messages):
    """Keep the first of word-for-word equal thinking blocks: a model copies a thought it finds many times over.

    The first stays, not the last, so the history already sent never changes and the prefix cache holds.
    Returns how many blocks left.
    """
    seen, dropped = set(), 0
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "thinking" and block.get("thinking"):
                if block["thinking"] in seen:
                    continue
                seen.add(block["thinking"])
            kept.append(block)
        if kept:
            dropped += len(content) - len(kept)
            message["content"] = kept
    return dropped
