from dataclasses import replace

from council.types import ConnectorError, Message

BUDGETS = {"claude": 100_000, "gemini": 100_000}
REPLY_ROOM = 2048
PICTURE_TOKENS = 900
FILE_SHARE = 0.65
CUT = "\n[The rest was cut to fit.]"


def estimate_tokens(text: str) -> int:
    plain = sum(c.isascii() for c in text)
    other = len(text.encode("utf-8")) - plain
    return plain // 3 + other // 2 + 4


def trim(text: str, budget: int) -> str:
    if estimate_tokens(text) <= budget:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle] + CUT) <= budget:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + CUT


def with_files(messages: list[Message], budget: int) -> tuple[list[Message], list[str]]:
    waiting = [(estimate_tokens(text), at, place) for at, m in enumerate(messages) for place, (_, text) in enumerate(m.files)]
    if not waiting:
        return messages, []
    room, share = int(budget * FILE_SHARE), {}
    for left, (cost, at, place) in zip(range(len(waiting), 0, -1), sorted(waiting)):
        share[at, place] = min(cost, room // left)
        room -= share[at, place]
    whole, short = [], []
    for at, message in enumerate(messages):
        parts = []
        for place, (name, text) in enumerate(message.files):
            kept = trim(text, max(share[at, place], 60))
            if kept != text:
                short.append(f"Only the first {max(1, round(100 * len(kept) / len(text)))}% of {name} fitted this model.")
            parts.append(f"--- File: {name} ---\n{kept}\n--- End of {name} ---")
        whole.append(replace(message, text="\n\n".join([*parts, message.text]), files=()) if parts else message)
    return whole, list(dict.fromkeys(short))


def cost_of(message: Message) -> int:
    return estimate_tokens(message.text) + PICTURE_TOKENS * len(message.pictures)


def budget_for(seat: str, local_context: int) -> int:
    return BUDGETS.get(seat) or max(local_context - REPLY_ROOM, 512)


def fit(messages: list[Message], budget: int) -> tuple[list[Message], int]:
    latest = messages[-1]
    used = cost_of(latest)
    if used > budget:
        other = " or ask Claude or Gemini instead" if budget < min(BUDGETS.values()) else " or split it into parts"
        raise ConnectorError("length", f"That message is too long for this model. Shorten it{other}.")
    kept = [latest]
    earlier = messages[:-1]
    while len(earlier) >= 2:
        pair = earlier[-2:]
        cost = sum(cost_of(m) for m in pair)
        if used + cost > budget:
            break
        kept = pair + kept
        used += cost
        earlier = earlier[:-2]
    return kept, len(earlier) // 2


def as_transcript(messages: list[Message]) -> str:
    if len(messages) == 1:
        return messages[0].text
    turns = "\n\n".join(
        f"[{'User' if m.role == 'user' else 'Assistant'}]\n{m.text}" for m in messages[:-1]
    )
    return (
        "The conversation so far, for context:\n\n<conversation>\n"
        f"{turns}\n</conversation>\n\nReply to the user's new message:\n\n{messages[-1].text}"
    )
