"""
Splits page text into overlapping chunks of roughly 500 tokens (~350 words).
Line breaks and indentation are preserved, because code samples depend on them.
"""


def _tail(lines: list[str], overlap_words: int) -> list[str]:
    """The last ~overlap_words words of a chunk, to repeat at the start of the next one."""
    out: list[str] = []
    total = 0
    for line in reversed(lines):
        words = line.split()
        if total + len(words) <= overlap_words:
            out.append(line)
            total += len(words)
        else:
            keep = overlap_words - total
            if keep > 0:
                out.append(" ".join(words[-keep:]))     # long prose line: repeat only its end
            break
    return list(reversed(out))


def chunk_text(text: str, target_words: int = 350, overlap_words: int = 50) -> list[str]:
    units: list[str] = []
    for raw in text.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        words = line.split()
        if len(words) > target_words:                   # one enormous line: cut it by words
            for i in range(0, len(words), target_words):
                units.append(" ".join(words[i:i + target_words]))
        else:
            units.append(line)                          # keeps leading indentation

    chunks: list[str] = []
    current: list[str] = []
    count = 0
    for unit in units:
        n = len(unit.split())
        if current and count + n > target_words:
            chunks.append("\n".join(current))
            current = _tail(current, overlap_words)
            count = sum(len(line.split()) for line in current)
        current.append(unit)
        count += n
    if current:
        chunks.append("\n".join(current))
    return chunks
