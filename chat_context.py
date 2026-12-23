"""Assemble a bounded context from the already permission-filtered conversation."""

from personal_store import PersonalError, guard_memory, terms


MAX_CONTEXT_CHARS = 10_000
MAX_CONTEXT_TURNS = 8
MAX_RECAP_CHARS = 650


def prepare_context(history, question):
    """Keep whole recent turns and build a small recap from relevant older user text."""
    turns = []
    for entry in history:
        if entry["role"] == "user" or not turns:
            turns.append([])
        turns[-1].append(entry)
    budget = max(1800, MAX_CONTEXT_CHARS - len(question))
    length = 0
    start = len(turns)
    for turn in reversed(turns[-MAX_CONTEXT_TURNS:]):
        chars = sum(len(entry.get("content") or "") + len(str(entry.get("tool_calls", ""))) for entry in turn)
        if length + chars > budget:
            break
        length += chars
        start -= 1
    kept = [entry for turn in turns[start:] for entry in turn]
    if not start:
        return kept, ""

    query = terms(question)
    snippets = []
    for turn in reversed(turns[:start]):
        if turn[0]["role"] != "user":
            continue
        content = " ".join(turn[0]["content"].split())
        if not content or not query.intersection(terms(content)):
            continue
        try:
            guard_memory(content)
        except PersonalError:
            continue
        snippets.append(content[:210])
        if len(snippets) == 3:
            break
    return kept, "\n".join(reversed(snippets))[:MAX_RECAP_CHARS]
