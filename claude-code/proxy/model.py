"""Which model the upstream serves and what its chat template takes."""

#: Models whose chat template renders a system turn in the middle of a conversation.
TAKES_SYSTEM_TURNS = ("nemochonk",)


def next_ask(name, answered, now):
    """When to ask the upstream for its model again; an unknown name is asked for on every request.

    Until the name is known NemoChonk's system turns go out as user text, so that failure is not remembered.
    """
    if answered:
        return now + 60
    return now + 10 if name else now
