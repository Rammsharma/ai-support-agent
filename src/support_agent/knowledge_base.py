"""Policy knowledge base with TF-IDF section retrieval.

The help-center articles are split on "## " headings so the agent gets one focused policy
section per hit instead of a whole article. The retriever has the same interface a vector
store would (search(query, k) -> hits), so it can be swapped for Pinecone/pgvector when the
KB grows past a few hundred sections.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from importlib import resources

_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "my",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "their",
        "them",
        "there",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "will",
        "with",
        "you",
        "your",
    ]
)


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


@dataclass(frozen=True)
class Section:
    article: str
    heading: str
    text: str


class KnowledgeBase:
    def __init__(self, sections: list[Section]):
        self.sections = sections
        self._tf = [Counter(_tokens(f"{s.heading} {s.heading} {s.text}")) for s in sections]
        df = Counter(term for tf in self._tf for term in tf)
        n = len(sections)
        self._idf = {term: math.log((n + 1) / (count + 1)) + 1 for term, count in df.items()}

    @classmethod
    def from_package(cls) -> "KnowledgeBase":
        kb_dir = resources.files("support_agent.data").joinpath("kb")
        sections: list[Section] = []
        for entry in sorted(kb_dir.iterdir(), key=lambda p: p.name):
            if entry.name.endswith(".md"):
                sections.extend(_split_markdown(entry.read_text("utf-8")))
        return cls(sections)

    def search(self, query: str, k: int = 3) -> list[dict]:
        q = _tokens(query)
        scored = []
        for section, tf in zip(self.sections, self._tf, strict=True):
            length = math.sqrt(sum(tf.values())) or 1.0
            score = sum(tf[t] * self._idf.get(t, 0.0) for t in q) / length
            if score > 0:
                scored.append((score, section))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {"article": s.article, "section": s.heading, "content": s.text, "score": round(sc, 3)}
            for sc, s in scored[:k]
        ]


def _split_markdown(markdown: str) -> list[Section]:
    article, sections = "", []
    heading, lines = None, []

    def flush():
        if heading and lines:
            sections.append(Section(article, heading, " ".join(lines).strip()))

    for line in markdown.splitlines():
        if line.startswith("# "):
            article = line[2:].strip()
        elif line.startswith("## "):
            flush()
            heading, lines = line[3:].strip(), []
        elif line.strip():
            lines.append(line.strip())
    flush()
    return sections
