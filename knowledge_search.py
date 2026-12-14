import re
from pathlib import Path


KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9.+#_-]*|[\u3400-\u9fff]+")
CHUNK_SIZE = 500


def keywords(text: str) -> set[str]:
    words = set()
    for token in TOKEN_PATTERN.findall(text.casefold()):
        if token.isascii():
            words.add(token.rstrip("."))
        elif len(token) == 1:
            words.add(token)
        else:
            words.update(token[index : index + 2] for index in range(len(token) - 1))
    return words


def search_notes(query: str) -> dict[str, list[dict[str, str]]]:
    query_words = keywords(query)
    if not query_words or not KNOWLEDGE_DIR.is_dir():
        return {"results": []}

    single_matches = {word for word in query_words if word.isascii() and len(word) > 1}
    if len(query_words) == 1:
        single_matches = query_words

    hits = []
    for path in sorted(KNOWLEDGE_DIR.iterdir()):
        if path.suffix.lower() not in {".md", ".txt"} or path.is_symlink() or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        filename_words = keywords(path.stem)
        for paragraph in re.split(r"\n[ \t]*\n", text):
            paragraph = paragraph.strip()
            for start in range(0, len(paragraph), CHUNK_SIZE):
                excerpt = paragraph[start : start + CHUNK_SIZE]
                excerpt_matches = query_words & keywords(excerpt)
                title_matches = query_words & filename_words
                matches = excerpt_matches | title_matches
                if len(matches) >= 2 or matches & single_matches:
                    score = 2 * len(excerpt_matches) + len(title_matches)
                    hits.append((score, {"source": path.name, "excerpt": excerpt}))

    hits.sort(key=lambda hit: hit[0], reverse=True)
    return {"results": [result for _, result in hits[:3]]}
