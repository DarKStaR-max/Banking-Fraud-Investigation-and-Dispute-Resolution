"""Policy retrieval-augmented generation index.

Policies are markdown files with front matter (doc_id, title, version, applies_to). Each
"## N. Section" becomes one chunk with a stable chunk ID (<doc_id>@v<version>#s<N>).
Embeddings come from Gemini when enabled; otherwise a deterministic local TF-IDF vectorizer
is used. Results below the relevance threshold are dropped and the retriever abstains."""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..config import get_settings
from ..schemas import Citation, PolicyResult
from .llm import LLMUnavailable, embed, gemini_enabled

log = logging.getLogger(__name__)

_STOP = set(
    "a an the and or of to in on for by with is are be must may any all this that it as at from not no "
    "or its their they which when where where shall should will can into than then there these those".split()
)


@dataclass(frozen=True)
class PolicyChunk:
    doc_id: str
    title: str
    version: str
    applies_to: tuple[str, ...]
    section: str
    chunk_id: str
    text: str


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOP and len(t) > 1]


def load_policy_chunks(policy_dir: str) -> list[PolicyChunk]:
    chunks: list[PolicyChunk] = []
    for path in sorted(Path(policy_dir).glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.DOTALL)
        if not m:
            log.warning("Skipping policy without front matter: %s", path.name)
            continue
        meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
        meta = {k.strip(): v.strip() for k, v in meta.items()}
        if not {"doc_id", "title", "version"} <= meta.keys():
            log.warning("Skipping policy with incomplete metadata: %s", path.name)
            continue
        applies = tuple(a.strip().upper() for a in meta.get("applies_to", "ALL").split(","))
        for sec in re.finditer(r"^##\s+(\d+)\.\s+(.+?)\n(.*?)(?=^##\s+|\Z)", m.group(2), re.DOTALL | re.MULTILINE):
            num, heading, body = sec.group(1), sec.group(2).strip(), " ".join(sec.group(3).split())
            chunks.append(
                PolicyChunk(
                    doc_id=meta["doc_id"],
                    title=meta["title"],
                    version=meta["version"],
                    applies_to=applies,
                    section=f"{num}. {heading}",
                    chunk_id=f"{meta['doc_id']}@v{meta['version']}#s{num}",
                    text=f"{heading}. {body}",
                )
            )
    return chunks


class _TfidfEmbedder:
    def __init__(self, corpus: list[str]):
        docs = [_tokens(t) for t in corpus]
        df = Counter(tok for d in docs for tok in set(d))
        self.vocab = {tok: i for i, tok in enumerate(sorted(df))}
        n = len(docs)
        self.idf = np.array([math.log((1 + n) / (1 + df[t])) + 1 for t in sorted(df)])

    def __call__(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), len(self.vocab)))
        for row, text in enumerate(texts):
            for tok, cnt in Counter(_tokens(text)).items():
                if tok in self.vocab:
                    out[row, self.vocab[tok]] = 1 + math.log(cnt)
        return out * self.idf


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


class PolicyIndex:
    def __init__(self, policy_dir: str, min_score: float, top_k: int):
        self.policy_dir = policy_dir
        self.min_score = min_score
        self.top_k = top_k
        self.chunks = load_policy_chunks(policy_dir)
        self.backend = "empty"
        self._matrix: np.ndarray | None = None
        if not self.chunks:
            return
        texts = [f"{c.title}. {c.text}" for c in self.chunks]
        if gemini_enabled():
            try:
                self._matrix = _normalize(np.array(embed(texts)))
                self.backend = "gemini"
            except LLMUnavailable:
                self._matrix = None
        if self._matrix is None:
            self._tfidf = _TfidfEmbedder(texts)
            self._matrix = _normalize(self._tfidf(texts))
            self.backend = "tfidf"

    def _embed_query(self, query: str) -> np.ndarray:
        if self.backend == "gemini":
            try:
                return _normalize(np.array(embed([query])))[0]
            except LLMUnavailable:
                log.warning("Query embedding failed; falling back to keyword scoring")
                texts = [f"{c.title}. {c.text}" for c in self.chunks]
                self._tfidf = _TfidfEmbedder(texts)
                self._matrix = _normalize(self._tfidf(texts))
                self.backend = "tfidf"
        return _normalize(self._tfidf([query]))[0]

    def search(self, query: str, allegation_type: str | None = None) -> PolicyResult:
        if not self.chunks or self._matrix is None:
            return PolicyResult(status="abstained", query=query, reason="No policy documents are indexed.")
        scores = self._matrix @ self._embed_query(query)
        threshold = get_settings().rag_min_score_gemini if self.backend == "gemini" else self.min_score
        candidates = []
        for idx in np.argsort(-scores):
            chunk, score = self.chunks[idx], float(scores[idx])
            applicable = (
                allegation_type is None or "ALL" in chunk.applies_to or allegation_type in chunk.applies_to
            )
            if score >= threshold and applicable:
                candidates.append((chunk, score))
            if len(candidates) >= self.top_k:
                break
        if not candidates:
            return PolicyResult(
                status="abstained",
                query=query,
                reason=(
                    f"No applicable policy passage met the relevance threshold ({threshold}) "
                    f"for allegation type {allegation_type or 'ANY'}. Manual policy review required."
                ),
            )
        return PolicyResult(
            status="found",
            query=query,
            citations=[
                Citation(
                    doc_id=c.doc_id, title=c.title, version=c.version, section=c.section,
                    chunk_id=c.chunk_id, text=c.text, score=round(s, 4),
                )
                for c, s in candidates
            ],
        )


_INDEX: PolicyIndex | None = None


def get_policy_index() -> PolicyIndex:
    global _INDEX
    s = get_settings()
    if _INDEX is None or _INDEX.policy_dir != s.policy_dir:
        _INDEX = PolicyIndex(s.policy_dir, s.rag_min_score, s.rag_top_k)
    return _INDEX


def reset_policy_index() -> None:
    global _INDEX
    _INDEX = None
