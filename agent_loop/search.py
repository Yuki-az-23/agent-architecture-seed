"""Search the project's own text: code, docs, saved papers and lessons from earlier tasks."""

from __future__ import annotations

import math
import re
import subprocess
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

CHUNK_LINES = (15, 40)  # a new section starts a new chunk once there are 15 lines, so short files stay whole
MAX_BYTES = 150_000  # larger files are data, not something to read
SECTION = re.compile(r"#{1,6} |def |class ")
FILLER = set(
    "a about after all an and any are as at be before but by can do does for from had has have how if in into is it its "
    "may must no not of on or our so than that the their them then there these they this to us was we what when where "
    "which while who why will with you your".split()
)
LESSONS = ".loop/lessons.md"


@dataclass
class Chunk:
    path: str
    line: int
    text: str


def words(text: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    found = [w for w in re.findall(r"[a-z0-9]+", spaced.lower()) if w not in FILLER]
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found]


def chunks(root: Path) -> Iterator[Chunk]:
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    for name in filter(None, listed.split("\0")):
        path = root / name
        if name.startswith(".loop/") and name != LESSONS or not path.is_file() or path.stat().st_size > MAX_BYTES:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        start = 0
        shortest, longest = CHUNK_LINES
        for end in range(1, len(lines) + 1):
            size = end - start
            if end == len(lines) or size == longest or size >= shortest and SECTION.match(lines[end]):
                yield Chunk(name, start + 1, "\n".join(lines[start:end]))
                start = end


def search(root: Path, query: str, limit: int = 6) -> list[Chunk]:
    """Rank chunks with BM25: rare words weigh more, and long chunks get no advantage."""
    found = list(chunks(root))
    counts = [Counter(words(chunk.path) + words(chunk.text)) for chunk in found]
    sizes = [count.total() for count in counts]
    average = sum(sizes) / max(len(sizes), 1)
    scores = [0.0] * len(found)
    for word in set(words(query)):
        holders = sum(word in count for count in counts)
        rarity = math.log(1 + (len(found) - holders + 0.5) / (holders + 0.5))
        for i, count in enumerate(counts):
            if word in count:
                scores[i] += rarity * count[word] * 2.5 / (count[word] + 1.5 * (0.25 + 0.75 * sizes[i] / average))
    ranked = sorted(zip(scores, found), key=lambda pair: -pair[0])
    return [chunk for score, chunk in ranked[:limit] if score > 0]


def show(chunk: Chunk, query: str) -> str:
    wanted = set(words(query))
    lines = [line.strip()[:240] for line in chunk.text.splitlines() if line.strip()]
    best = sorted(range(len(lines)), key=lambda i: -len(wanted & set(words(lines[i]))))[:5]
    return "\n".join([f"{chunk.path}:{chunk.line}", *(f"    {lines[i]}" for i in sorted(best))])
