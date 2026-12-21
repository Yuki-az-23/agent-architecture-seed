"""Look a paper up in the public registries, so that an invented one is never accepted."""

from __future__ import annotations

import difflib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

LIBRARY = "docs/research"
ARXIV = re.compile(r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?")
DOI = re.compile(r"10\.\d{4,9}/\S+")
ATOM = "{http://www.w3.org/2005/Atom}"
WAITS = (3, 15)  # seconds before the first and the second try, because arXiv asks for three between two requests


class Unreachable(Exception):
    """The registry gave no usable answer, which says nothing about the paper."""


@dataclass(frozen=True)
class Paper:
    id: str
    title: str
    abstract: str
    url: str

    @property
    def file(self) -> str:
        return f"{LIBRARY}/{re.sub(r'[^a-z0-9]+', '-', self.id.lower())}.md"


def lookup(text: str) -> Paper | None:
    """The registry's own record for an arXiv ID or DOI, or None when there is no such paper."""
    doi = DOI.search(text)
    arxiv = ARXIV.search(text)
    try:
        if doi and "arxiv" not in text.lower():
            return from_crossref(doi.group())
        return from_arxiv(arxiv.group(1)) if arxiv else None
    except (ElementTree.ParseError, ValueError, LookupError) as error:
        raise Unreachable(f"The registry's answer about {text} can't be read") from error


def from_arxiv(number: str) -> Paper | None:
    feed = fetch(f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(number)}")
    entry = ElementTree.fromstring(feed).find(f"{ATOM}entry") if feed else None
    if entry is None or tidy(entry.findtext(f"{ATOM}title")) in ("", "Error"):
        return None
    return Paper(
        id=f"arXiv:{number}",
        title=tidy(entry.findtext(f"{ATOM}title")),
        abstract=tidy(entry.findtext(f"{ATOM}summary")),
        url=f"https://arxiv.org/abs/{number}",
    )


def from_crossref(doi: str) -> Paper | None:
    record = fetch(f"https://api.crossref.org/works/{urllib.parse.quote(doi)}")
    if not record:
        return None
    work = json.loads(record)["message"]
    return Paper(
        id=f"doi:{doi}",
        title=tidy(": ".join([*(work.get("title") or []), *(work.get("subtitle") or [])])),
        abstract=tidy(re.sub(r"<[^>]+>", " ", work.get("abstract", ""))),
        url=f"https://doi.org/{doi}",
    )


def fetch(url: str) -> bytes | None:
    trouble = ""
    for wait in WAITS:
        time.sleep(wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "agent-loop"}), timeout=30) as reply:
                return reply.read()
        except urllib.error.HTTPError as error:
            if error.code in (400, 404):
                return None
            trouble = str(error)
        except (OSError, http.client.HTTPException) as error:
            trouble = str(getattr(error, "reason", error))
    raise Unreachable(f"{urllib.parse.urlsplit(url).hostname} did not answer: {trouble}")


def tidy(text: str | None) -> str:
    return " ".join((text or "").split())


def plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def same_title(one: str, other: str) -> bool:
    """Compare as far as the shorter title goes, because subtitles are often left out."""
    one, other = plain(one), plain(other)
    size = min(len(one), len(other))
    return size > 10 and difflib.SequenceMatcher(None, one[:size], other[:size]).ratio() > 0.85


def quotes(paper: Paper, sentence: str) -> bool:
    """Is this sentence really in the abstract? Two or three words would prove nothing."""
    return len(sentence.split()) > 4 and plain(sentence) in plain(paper.abstract)


def save(root: Path, paper: Paper) -> None:
    path = root / paper.file
    path.parent.mkdir(parents=True, exist_ok=True)
    abstract = paper.abstract or "The registry has no abstract for this paper."
    path.write_text(f"# {paper.title}\n\n`{paper.id}`, {paper.url}\n\n## Abstract\n\n{abstract}\n", encoding="utf-8")
