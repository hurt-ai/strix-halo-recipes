"""Tools the client loads late or changes in the middle of a conversation."""
import json

DEFINITION_KEYS = ("name", "description", "input_schema")


def referenced_names(messages):
    names = []
    for msg in messages:
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
                continue
            for part in block["content"]:
                if part.get("type") == "tool_reference" and part.get("tool_name"):
                    names.append(part["tool_name"])
    return names


def tool_definition_text(tool):
    spec = {k: tool[k] for k in ("name", "description", "input_schema") if k in tool}
    return (f"Tool {tool['name']} is now loaded and callable. Its definition:\n"
            + json.dumps(spec, ensure_ascii=False))


def tool_change_text(block):
    """Text for a tool_addition/tool_removal block; the tool is the nested `tool` object or the block."""
    tool = block.get("tool") if isinstance(block.get("tool"), dict) else block
    name = tool.get("name") or block.get("tool_name") or "?"
    if block.get("type") == "tool_removal":
        return f"Tool {name} is no longer available."
    spec = {k: tool[k] for k in DEFINITION_KEYS if k in tool}
    if len(spec) > 1:
        return f"Tool {name} is now available and callable. Its definition:\n" + json.dumps(spec, ensure_ascii=False)
    return f"Tool {name} is now available and callable."


def apply_tool_change(block, body):
    """Apply a tool_addition/tool_removal block to `body["tools"]`: gufo only lets the model call declared tools."""
    tool = block.get("tool") if isinstance(block.get("tool"), dict) else block
    definition = tool.get("definition") if tool.get("type") == "tool_definition" else tool
    name = (definition or {}).get("name") or tool.get("name") or block.get("tool_name")
    tools = body.setdefault("tools", [])
    index = next((i for i, t in enumerate(tools) if isinstance(t, dict) and t.get("name") == name), None)
    if block.get("type") == "tool_removal":
        if index is not None:
            tools.pop(index)
        return
    if isinstance(definition, dict) and "input_schema" in definition:
        spec = {k: definition[k] for k in DEFINITION_KEYS if k in definition}
        if index is None:
            tools.append(spec)
        else:
            tools[index] = spec


def rewrite(body, mode):
    """Return the request body with every tool_reference translated; count of references."""
    messages = body.get("messages") or []
    names = referenced_names(messages)
    if mode == "off":
        return body, len(names)
    tools = {t.get("name"): t for t in body.get("tools") or [] if isinstance(t, dict)}
    if mode == "strip" and body.get("tools"):
        body["tools"] = [t for t in body["tools"] if not (isinstance(t, dict) and t.get("defer_loading"))]
    if not names:
        return body, 0
    for msg in messages:
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
                continue
            parts = []
            for part in block["content"]:
                if part.get("type") != "tool_reference":
                    parts.append(part)
                    continue
                name = part.get("tool_name", "")
                tool = tools.get(name)
                if tool is None:
                    text = f"Tool {name} was requested but is not among the available tools."
                elif mode in ("inline", "strip"):
                    text = tool_definition_text(tool)
                else:
                    text = f"Tool {name} is now loaded and callable."
                parts.append({"type": "text", "text": text})
            block["content"] = parts
    if mode == "undefer":
        for name in names:
            if name in tools:
                tools[name].pop("defer_loading", None)
    return body, len(names)


def drop_server_tools(body, kept=lambda tool: False):
    """Take out the tools only Anthropic's servers run: gufo answers 400 to them. Returns the types taken out."""
    tools = body.get("tools") or []
    dropped = [t for t in tools if isinstance(t, dict) and t.get("type") not in (None, "custom") and not kept(t)]
    if not dropped:
        return []
    body["tools"] = [t for t in tools if t not in dropped]
    choice = body.get("tool_choice") or {}
    if not body["tools"] or choice.get("name") in [t.get("name") for t in dropped]:
        body.pop("tool_choice", None)
    if not body["tools"]:
        del body["tools"]
    return [t["type"] for t in dropped]
