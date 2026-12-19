"""Hybrid Scientific RAG supporting PostgreSQL PGVector+tsvector and in-memory BM25+Cosine RRF."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import httpx
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph

logger = logging.getLogger("geoharvest_ai.atlas.rag")

RagBackendName = Literal["in_memory_hybrid", "pgvector_hybrid"]
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_RRF_K = 60.0
_EMBED_DIM = 1024


class RagDocument(BaseModel):
    """Immutable scientific literature / physical equation chunk indexed by Atlas RAG."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    equation_id: str | None = None
    citation: str | None = None


class RagHit(BaseModel):
    """Ranked scientific RAG retrieval hit with reciprocal rank fusion provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    title: str
    content: str
    tags: list[str] = Field(default_factory=list)
    equation_id: str | None = None
    citation: str | None = None
    score: float
    bm25_rank: int | None = None
    vector_rank: int | None = None
    backend: RagBackendName = "in_memory_hybrid"


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _char_ngrams(text: str, n: int = 4) -> list[str]:
    clean = re.sub(r"\s+", " ", text.lower()).strip()
    if len(clean) < n:
        return [clean] if clean else []
    return [clean[i : i + n] for i in range(len(clean) - n + 1)]


def _hashed_embedding(text: str, dim: int = _EMBED_DIM) -> np.ndarray:
    """Deterministic unit-normalized feature-hashed embedding (zero external dependencies)."""
    vec = np.zeros(dim, dtype=np.float32)
    features = _tokenize(text) + _char_ngrams(text, 4)
    if not features:
        return vec
    counts = Counter(features)
    for feat, freq in counts.items():
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest[:4], "little")
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        idx = h % dim
        vec[idx] += sign * (1.0 + math.log(float(freq)))
    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        vec /= norm
    return vec


def load_ontology_rag_documents(
    ontology_path: Path | str = "configs/physical_ontology.yaml",
) -> list[RagDocument]:
    """Extract equations, physical variables, and causal citations from the symbolic ontology."""
    path = Path(ontology_path)
    if not path.is_file():
        return []
    kg = PhysicalKnowledgeGraph.from_yaml(path)
    docs: list[RagDocument] = []

    for eq_id, eq in kg.config.equations.items():
        related_edges = [e for e in kg.config.edges if e.equation_id == eq_id]
        edge_summary = "; ".join(
            f"{e.source} -> {e.target} ({e.relationship}, sign={e.expected_sign}, "
            f"lags={e.allowed_lags_months})"
            for e in related_edges
        )
        content = (
            f"{eq.name}. Formula: {eq.formula}. {eq.description} "
            + (f"Causal relationships: {edge_summary}. " if edge_summary else "")
            + f"Citation: {eq.citation}."
        )
        tags = ["ontology", "equation", eq_id] + sorted(
            {v for e in related_edges for v in (e.source, e.target)}
        )
        docs.append(
            RagDocument(
                doc_id=f"ontology_eq_{eq_id}",
                title=eq.name,
                content=content,
                tags=tags,
                equation_id=eq_id,
                citation=eq.citation,
            )
        )

    for node in kg.config.nodes:
        docs.append(
            RagDocument(
                doc_id=f"ontology_node_{node.name}",
                title=f"Physical Variable: {node.name} ({node.units})",
                content=(
                    f"Variable {node.name} belongs to category {node.category} with units "
                    f"{node.units} and valid physical range {list(node.valid_range)}. "
                    f"Exogenous driver: {node.exogenous_driver}. {node.description}"
                ),
                tags=["ontology", "variable", node.category, node.name],
                equation_id=None,
                citation=f"GeoHarvest AI Physical Ontology v{kg.config.version}",
            )
        )

    return docs


def load_markdown_rag_documents(
    md_path: Path | str = "docs/ARCHITECTURE_DECISIONS.md",
    *,
    doc_prefix: str = "adr",
) -> list[RagDocument]:
    """Split a Markdown architecture/scientific document into heading-delimited chunks."""
    path = Path(md_path)
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^(?=#{2,3}\s+)", text)
    docs: list[RagDocument] = []
    for idx, section in enumerate(sections, start=1):
        block = section.strip()
        if len(block) < 40:
            continue
        lines = block.splitlines()
        title = re.sub(r"^#{1,6}\s+", "", lines[0]).strip() or f"{path.stem} Section {idx}"
        body = "\n".join(lines[1:]).strip() or title
        tags = [doc_prefix, path.stem.lower()]
        low = block.lower()
        for kw in (
            "zanskar",
            "leh",
            "nubra",
            "changthang",
            "snow",
            "lst",
            "western disturbance",
            "pcmci",
            "conformal",
            "vram",
            "gpu_lease",
            "spatial support",
            "isolation forest",
            "fforma",
            "gnn",
        ):
            if kw in low:
                tags.append(kw.replace(" ", "_"))
        docs.append(
            RagDocument(
                doc_id=f"{doc_prefix}_{idx:02d}",
                title=title,
                content=f"{title}\n{body}",
                tags=sorted(set(tags)),
                equation_id=None,
                citation=f"{path.name} — {title}",
            )
        )
    return docs


class HybridScientificRAG:
    """Hybrid BM25 + Cosine RRF retriever with optional PostgreSQL PGVector + tsvector backend."""

    def __init__(
        self,
        *,
        postgres_dsn: str | None = None,
        ollama_base_url: str = "http://127.0.0.1:11434",
        embedding_model: str = "qwen3-embedding:0.6b",
        embedding_dim: int = _EMBED_DIM,
        fallback_to_memory: bool = True,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._postgres_dsn = postgres_dsn.strip() if postgres_dsn and postgres_dsn.strip() else None
        self._ollama_base_url = ollama_base_url.rstrip("/")
        self._embedding_model = embedding_model
        self._embedding_dim = int(embedding_dim)
        self._fallback_to_memory = bool(fallback_to_memory)
        self._http_client = http_client

        self._docs: dict[str, RagDocument] = {}
        self._doc_order: list[str] = []
        self._doc_tokens: list[list[str]] = []
        self._doc_tf: list[Counter[str]] = []
        self._df: Counter[str] = Counter()
        self._avgdl: float = 1.0
        self._tfidf_vectors: list[dict[str, float]] = []
        self._tfidf_norms: list[float] = []

    @classmethod
    def from_default_corpus(
        cls,
        *,
        ontology_path: Path | str = "configs/physical_ontology.yaml",
        adr_path: Path | str = "docs/ARCHITECTURE_DECISIONS.md",
        extra_docs: Sequence[RagDocument] = (),
        postgres_dsn: str | None = None,
        ollama_base_url: str = "http://127.0.0.1:11434",
    ) -> HybridScientificRAG:
        """Create and index a HybridScientificRAG loaded with ontology + ADR literature."""
        rag = cls(postgres_dsn=postgres_dsn, ollama_base_url=ollama_base_url)
        docs = (
            load_ontology_rag_documents(ontology_path)
            + load_markdown_rag_documents(adr_path)
            + list(extra_docs)
        )
        if docs:
            rag.add_documents(docs)
        return rag

    @property
    def document_count(self) -> int:
        """Return total number of indexed scientific chunks in memory."""
        return len(self._docs)

    @property
    def active_backend(self) -> RagBackendName:
        """Return configured primary backend name."""
        return "pgvector_hybrid" if self._postgres_dsn else "in_memory_hybrid"

    def _compute_embedding(self, text: str) -> list[float]:
        """Generate embedding via local Ollama or deterministic hashed-projection fallback."""
        url = f"{self._ollama_base_url}/api/embeddings"
        payload = {"model": self._embedding_model, "prompt": text}
        try:
            if self._http_client is not None:
                resp = self._http_client.post(url, json=payload, timeout=5.0)
            else:
                with httpx.Client(timeout=5.0) as client:
                    resp = client.post(url, json=payload)
            resp.raise_for_status()
            emb = resp.json().get("embedding")
            if isinstance(emb, list) and len(emb) == self._embedding_dim:
                return [float(x) for x in emb]
        except Exception:
            pass
        return _hashed_embedding(text, self._embedding_dim).tolist()

    def _rebuild_memory_index(self) -> None:
        self._doc_order = list(self._docs.keys())
        self._doc_tokens = []
        self._doc_tf = []
        self._df = Counter()

        for doc_id in self._doc_order:
            doc = self._docs[doc_id]
            full_text = f"{doc.title} {doc.content} {' '.join(doc.tags)} {doc.citation or ''}"
            toks = _tokenize(full_text)
            self._doc_tokens.append(toks)
            tf = Counter(toks)
            self._doc_tf.append(tf)
            for term in tf:
                self._df[term] += 1

        n_docs = len(self._doc_order)
        total_len = sum(len(t) for t in self._doc_tokens)
        self._avgdl = (total_len / float(n_docs)) if n_docs > 0 else 1.0

        # Build sparse TF-IDF vectors combining word unigrams and char 4-grams
        combined_df: Counter[str] = Counter()
        raw_feats: list[Counter[str]] = []
        for doc_id in self._doc_order:
            doc = self._docs[doc_id]
            full_text = f"{doc.title} {doc.content} {' '.join(doc.tags)}"
            feats = Counter(_tokenize(full_text) + _char_ngrams(full_text, 4))
            raw_feats.append(feats)
            for f in feats:
                combined_df[f] += 1

        self._tfidf_vectors = []
        self._tfidf_norms = []
        for feats in raw_feats:
            vec: dict[str, float] = {}
            sq_sum = 0.0
            for term, freq in feats.items():
                idf = math.log((n_docs + 1.0) / (combined_df[term] + 1.0)) + 1.0
                val = (1.0 + math.log(float(freq))) * idf
                vec[term] = val
                sq_sum += val * val
            self._tfidf_vectors.append(vec)
            self._tfidf_norms.append(math.sqrt(sq_sum) if sq_sum > 0.0 else 1.0)

    def add_documents(self, docs: Sequence[RagDocument]) -> int:
        """Index ``RagDocument`` chunks into memory and (if configured) PostgreSQL PGVector."""
        for doc in docs:
            self._docs[doc.doc_id] = doc
        self._rebuild_memory_index()

        if self._postgres_dsn:
            try:
                self._upsert_pgvector(docs)
            except Exception as exc:
                if not self._fallback_to_memory:
                    raise
                logger.warning("PGVector upsert unavailable, using in-memory RAG: %s", exc)
        return len(docs)

    def _upsert_pgvector(self, docs: Sequence[RagDocument]) -> None:
        import psycopg
        from pgvector.psycopg import register_vector

        assert self._postgres_dsn is not None
        with psycopg.connect(self._postgres_dsn) as conn:
            register_vector(conn)
            with conn.cursor() as cur:
                for doc in docs:
                    emb = self._compute_embedding(f"{doc.title}\n{doc.content}")
                    cur.execute(
                        """
                        INSERT INTO atlas_rag_documents (
                            doc_id, title, content, tags, equation_id, citation, embedding
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (doc_id) DO UPDATE SET
                            title = EXCLUDED.title,
                            content = EXCLUDED.content,
                            tags = EXCLUDED.tags,
                            equation_id = EXCLUDED.equation_id,
                            citation = EXCLUDED.citation,
                            embedding = EXCLUDED.embedding
                        """,
                        (
                            doc.doc_id,
                            doc.title,
                            doc.content,
                            doc.tags,
                            doc.equation_id,
                            doc.citation,
                            emb,
                        ),
                    )
            conn.commit()

    def _retrieve_pgvector(
        self,
        query: str,
        *,
        top_k: int,
        filter_tags: Sequence[str] | None,
    ) -> list[RagHit]:
        import psycopg
        from pgvector.psycopg import register_vector

        assert self._postgres_dsn is not None
        q_emb = self._compute_embedding(query)
        tag_list = [t.strip().lower() for t in (filter_tags or ()) if t.strip()]
        candidate_k = max(top_k * 4, 20)

        with psycopg.connect(self._postgres_dsn) as conn:
            register_vector(conn)
            with conn.cursor() as cur:
                tag_clause = "AND tags && %s::text[]" if tag_list else ""
                vec_params: list[Any] = [q_emb]
                if tag_list:
                    vec_params.append(tag_list)
                vec_params.append(candidate_k)
                cur.execute(
                    f"""
                    SELECT doc_id, title, content, tags, equation_id, citation
                    FROM atlas_rag_documents
                    WHERE TRUE {tag_clause}
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    vec_params,
                )
                vec_rows = cur.fetchall()

                bm25_params: list[Any] = [query]
                if tag_list:
                    bm25_params.append(tag_list)
                bm25_params.extend([query, candidate_k])
                cur.execute(
                    f"""
                    SELECT doc_id, title, content, tags, equation_id, citation
                    FROM atlas_rag_documents
                    WHERE tsv @@ plainto_tsquery('english', %s) {tag_clause}
                    ORDER BY ts_rank_cd(tsv, plainto_tsquery('english', %s)) DESC
                    LIMIT %s
                    """,
                    bm25_params,
                )
                bm25_rows = cur.fetchall()

        meta: dict[str, tuple[str, str, list[str], str | None, str | None]] = {}
        vec_ranks: dict[str, int] = {}
        bm25_ranks: dict[str, int] = {}

        for rank, row in enumerate(vec_rows, start=1):
            did = str(row[0])
            vec_ranks[did] = rank
            meta[did] = (str(row[1]), str(row[2]), list(row[3] or []), row[4], row[5])

        for rank, row in enumerate(bm25_rows, start=1):
            did = str(row[0])
            bm25_ranks[did] = rank
            meta[did] = (str(row[1]), str(row[2]), list(row[3] or []), row[4], row[5])

        scored: list[tuple[float, str]] = []
        for did in meta:
            score = 0.0
            if did in bm25_ranks:
                score += 1.0 / (_RRF_K + bm25_ranks[did])
            if did in vec_ranks:
                score += 1.0 / (_RRF_K + vec_ranks[did])
            scored.append((score, did))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))

        hits: list[RagHit] = []
        for score, did in scored[:top_k]:
            title, content, tags, eq_id, citation = meta[did]
            hits.append(
                RagHit(
                    doc_id=did,
                    title=title,
                    content=content,
                    tags=tags,
                    equation_id=eq_id,
                    citation=citation,
                    score=round(score, 6),
                    bm25_rank=bm25_ranks.get(did),
                    vector_rank=vec_ranks.get(did),
                    backend="pgvector_hybrid",
                )
            )
        return hits

    def _retrieve_memory(
        self,
        query: str,
        *,
        top_k: int,
        filter_tags: Sequence[str] | None,
    ) -> list[RagHit]:
        if not self._doc_order:
            return []

        tag_filter = {t.strip().lower() for t in (filter_tags or ()) if t.strip()}
        eligible_indices = [
            idx
            for idx, did in enumerate(self._doc_order)
            if not tag_filter
            or bool(tag_filter.intersection({t.lower() for t in self._docs[did].tags}))
        ]
        if not eligible_indices:
            return []

        n_docs = len(self._doc_order)
        q_tokens = _tokenize(query)

        # 1. BM25 scoring (k1=1.5, b=0.75)
        k1 = 1.5
        b = 0.75
        bm25_scores: list[tuple[float, int]] = []
        for idx in eligible_indices:
            dl = len(self._doc_tokens[idx]) or 1
            tf_map = self._doc_tf[idx]
            s = 0.0
            for term in q_tokens:
                freq = tf_map.get(term, 0)
                if freq <= 0:
                    continue
                df = self._df.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = freq + k1 * (1.0 - b + b * (dl / self._avgdl))
                s += idf * ((freq * (k1 + 1.0)) / denom)
            bm25_scores.append((s, idx))
        bm25_scores.sort(key=lambda pair: (-pair[0], self._doc_order[pair[1]]))

        # 2. TF-IDF + char 4-gram cosine similarity
        q_feats = Counter(q_tokens + _char_ngrams(query, 4))
        q_vec: dict[str, float] = {}
        q_sq = 0.0
        for feat, freq in q_feats.items():
            val = 1.0 + math.log(float(freq))
            q_vec[feat] = val
            q_sq += val * val
        q_norm = math.sqrt(q_sq) if q_sq > 0.0 else 1.0

        cos_scores: list[tuple[float, int]] = []
        for idx in eligible_indices:
            d_vec = self._tfidf_vectors[idx]
            dot = sum(val * d_vec[f] for f, val in q_vec.items() if f in d_vec)
            cos = dot / (q_norm * self._tfidf_norms[idx]) if dot > 0.0 else 0.0
            cos_scores.append((cos, idx))
        cos_scores.sort(key=lambda pair: (-pair[0], self._doc_order[pair[1]]))

        bm25_rank_map = {idx: rank for rank, (sc, idx) in enumerate(bm25_scores, start=1) if sc > 0}
        vec_rank_map = {idx: rank for rank, (sc, idx) in enumerate(cos_scores, start=1) if sc > 0}

        # 3. Reciprocal Rank Fusion
        fused: list[tuple[float, int]] = []
        for idx in eligible_indices:
            r_bm25 = bm25_rank_map.get(idx)
            r_vec = vec_rank_map.get(idx)
            if r_bm25 is None and r_vec is None:
                continue
            rrf = (1.0 / (_RRF_K + r_bm25) if r_bm25 is not None else 0.0) + (
                1.0 / (_RRF_K + r_vec) if r_vec is not None else 0.0
            )
            fused.append((rrf, idx))
        fused.sort(key=lambda pair: (-pair[0], self._doc_order[pair[1]]))

        hits: list[RagHit] = []
        for score, idx in fused[:top_k]:
            doc = self._docs[self._doc_order[idx]]
            hits.append(
                RagHit(
                    doc_id=doc.doc_id,
                    title=doc.title,
                    content=doc.content,
                    tags=list(doc.tags),
                    equation_id=doc.equation_id,
                    citation=doc.citation,
                    score=round(score, 6),
                    bm25_rank=bm25_rank_map.get(idx),
                    vector_rank=vec_rank_map.get(idx),
                    backend="in_memory_hybrid",
                )
            )
        return hits

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 4,
        filter_tags: Sequence[str] | None = None,
    ) -> list[RagHit]:
        """Retrieve top-k hybrid BM25 + semantic hits."""
        if top_k < 1 or not query.strip():
            return []
        if self._postgres_dsn:
            try:
                return self._retrieve_pgvector(query, top_k=top_k, filter_tags=filter_tags)
            except Exception as exc:
                if not self._fallback_to_memory:
                    raise
                logger.warning("PGVector retrieval unavailable, falling back to memory: %s", exc)
        return self._retrieve_memory(query, top_k=top_k, filter_tags=filter_tags)


__all__ = [
    "HybridScientificRAG",
    "RagBackendName",
    "RagDocument",
    "RagHit",
    "load_markdown_rag_documents",
    "load_ontology_rag_documents",
]
