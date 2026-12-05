import logging
import re
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Plus

from .assets import MODELS, verified_model
from .domain import SERVICES, TOKEN_PATTERN
from .generation import synthesize
from .store import digest


LOGGER = logging.getLogger(__name__)
WORDS = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*")
STOP = set("a an and are after at became before by for from in is of on or the this to while with".split())
PASSAGES = re.compile(r"[^\n]+")
CAUSE = re.compile(r"(?:Possible cause|Confirmed cause in this historical incident): ([^.\n]+)", re.I)
CHECK = re.compile(r"(?:Diagnostic check|used this diagnostic check): ([^.\n]+)", re.I)
CONTRADICTION = re.compile(r"Counterevidence: ([^.\n]+)", re.I)


def words(text):
    result = [word for word in WORDS.findall(text.lower()) if word not in STOP]
    return result + [code.lower().replace(" ", "-") for code in TOKEN_PATTERN.findall(text)]


def sections(documents):
    result = []
    for document in documents:
        matches = list(PASSAGES.finditer(document["content"]))
        for start in range(0, len(matches), 3):
            first, last = matches[start], matches[min(start + 2, len(matches) - 1)]
            excerpt = document["content"][first.start():last.end()]
            for offset in range(0, len(excerpt), 750):
                text = excerpt[offset:offset + 750]
                begin = first.start() + offset
                result.append({
                    "id": f'{document["document_id"]}:{document["version"]}:{begin}',
                    "document_id": document["document_id"], "version": document["version"],
                    "title": document["title"], "service": document["service"], "kind": document["kind"],
                    "available_at": document["available_at"], "source": document["source"],
                    "digest": document["digest"], "start": begin, "end": begin + len(text), "excerpt": text,
                })
    return result


@lru_cache(maxsize=1)
def encoder():
    folder = verified_model("encoder")
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(3)
    return SentenceTransformer(str(folder), device="cpu", local_files_only=True)


@lru_cache(maxsize=1024)
def embedding(representation):
    return encoder().encode(representation, normalize_embeddings=True, show_progress_bar=False)


@lru_cache(maxsize=24)
def passage_embeddings(representations):
    return encoder().encode(list(representations), batch_size=24, normalize_embeddings=True, show_progress_bar=False)


def rank(query, passages, method="hybrid", top=8):
    if not passages or not words(query):
        return []
    tokenized = [words(p["title"] + " " + p["excerpt"]) for p in passages]
    query_tokens = words(query)
    query_set = set(query_tokens)
    scores = {}
    if method in ("lexical", "hybrid"):
        bm25 = BM25Plus(tokenized).get_scores(query_tokens)
        lexical = sorted(
            (index for index, tokens in enumerate(tokenized) if query_set.intersection(tokens)),
            key=lambda index: (-bm25[index], passages[index]["id"]),
        )
        for position, index in enumerate(lexical[:30], 1):
            scores[index] = 1 / (25 + position)
    if method in ("dense", "hybrid"):
        query_vector = embedding(query)
        representations = tuple(p["title"] + " " + p["excerpt"] for p in passages)
        similarity = np.asarray(passage_embeddings(representations)) @ query_vector
        dense = sorted(
            (index for index in range(len(passages)) if similarity[index] >= 0.22),
            key=lambda index: (-similarity[index], passages[index]["id"]),
        )
        for position, index in enumerate(dense[:30], 1):
            scores[index] = scores.get(index, 0) + 1 / (25 + position)
    ranked = sorted(scores, key=lambda index: (-scores[index], passages[index]["id"]))
    distinct, seen, texts = [], set(), set()
    for index in ranked:
        passage = passages[index]
        key = (passage["document_id"], passage["version"])
        text_key = (passage["kind"], passage["excerpt"])
        if key in seen or text_key in texts:
            continue
        seen.add(key)
        texts.add(text_key)
        distinct.append(passage | {"retrieval_score": round(scores[index], 5)})
    return distinct[:top]


def eligible_documents(db, ticket, actor, cutoff):
    services = (ticket["service"], *SERVICES[ticket["service"]])
    placeholders = ",".join("?" for _ in services)
    return [dict(row) for row in db.execute(
        f"""SELECT * FROM evidence WHERE environment = ? AND service IN ({placeholders}) AND min_tier <= ?
            AND revoked = 0 AND occurred_at <= ? AND available_at <= ?
            AND (retired_at IS NULL OR retired_at > ?)
            ORDER BY document_id, version""",
        (ticket["environment"], *services, actor["tier"], cutoff, cutoff, cutoff),
    )]


def hypotheses(query, sources):
    current_tokens = set(words(TOKEN_PATTERN.sub(" ", query)))
    current_codes = set(TOKEN_PATTERN.findall(query))
    result = {}
    for source in sources:
        excerpt = source["excerpt"]
        if not (cause := CAUSE.search(excerpt)):
            continue
        observed = excerpt[:cause.start()]
        evidence_tokens = set(words(TOKEN_PATTERN.sub(" ", observed)))
        strong = current_tokens & evidence_tokens
        has_signal = len(strong - set(words(source["service"]))) >= 4
        exact = bool(current_codes & set(TOKEN_PATTERN.findall(observed)))
        if not (has_signal or exact and len(strong - set(words(source["service"]))) >= 2):
            continue
        name = cause.group(1).strip()
        if name in result:
            entry = result[name]
            entry["citations"].append(source["id"])
            continue
        diagnostic = CHECK.search(excerpt)
        result[name] = {"id": str(len(result) + 1), "claim": name, "citations": [source["id"]],
                        "diagnostic": diagnostic.group(1) if diagnostic else None,
                        "basis": "Similar symptoms in retrieved evidence. Verify against current incident telemetry."}
    conflicts = {}
    for source in sources:
        cause, observation = CAUSE.search(source["excerpt"]), CONTRADICTION.search(source["excerpt"])
        if cause and observation and observation.group(1).lower() in query.lower():
            name = cause.group(1)
            conflicts[name] = {"cause": name, "observation": observation.group(1), "citation": source["id"]}
    return [entry for name, entry in result.items() if name not in conflicts][:4], list(conflicts.values())


def analyze(ticket, documents):
    query = " ".join(ticket[field] for field in ("summary", "description", "logs"))
    pages = sections(documents)
    used = "hybrid"
    try:
        sources = rank(query, pages)
    except (FileNotFoundError, ImportError, OSError, RuntimeError, ValueError) as failure:
        LOGGER.warning("dense_unavailable type=%s", type(failure).__name__)
        sources = rank(query, pages, method="lexical")
        used = "lexical"
    result = {"sources": sources, "hypotheses": [], "retrieval": used,
              "corpus": digest("".join(doc["digest"] for doc in documents)),
              "candidate_count": 0}
    candidates, conflicts = hypotheses(query, sources)
    result["counterevidence"] = conflicts
    if not candidates:
        return "insufficient_evidence", result
    result["candidate_count"] = len(candidates)
    state = "ready"
    try:
        ordered = synthesize(query, candidates, sources)
        result["generator"] = MODELS["generator"][1]
    except (EOFError, ImportError, OSError, RuntimeError, ValueError) as failure:
        LOGGER.warning("generation_unavailable type=%s", type(failure).__name__)
        ordered, state = candidates, "evidence_only"
        result["generation_status"] = "timeout" if isinstance(failure, TimeoutError) else "unavailable"
    for index, item in enumerate(ordered, 1):
        item["rank"] = index
        item["alternatives"] = [other["claim"] for other in candidates if other["id"] != item["id"]]
    return state, result | {"hypotheses": ordered}
