"""Plan-aware vector search over policy chunks."""

from dataclasses import dataclass

from app.db import connect, to_vector_literal
from app.rag.embeddings import embed_query


@dataclass
class RetrievedChunk:
    id: str
    doc_title: str
    section: str
    plans: list[str]
    content: str
    similarity: float  # cosine similarity: 1.0 = same meaning, near 0 = unrelated


def retrieve(question: str, plan: str | None = None, k: int = 5) -> list[RetrievedChunk]:
    """Return the k chunks most similar in meaning to the question.

    plan=None   -> search every section (used before the customer is verified,
                   e.g. "What does the Business plan cost?").
    plan="starter" -> only sections labeled Starter or All plans, so a customer
                   never receives rules from a plan they are not on.
    """
    query_vector = to_vector_literal(embed_query(question))

    sql = """
        SELECT id, doc_title, section, plans, content,
               1 - (embedding <=> %(vec)s::vector) AS similarity
        FROM policy_chunks
        {where}
        ORDER BY embedding <=> %(vec)s::vector
        LIMIT %(k)s
    """
    params = {"vec": query_vector, "k": k}
    where = ""
    if plan:
        # "&&" means "the two arrays share at least one element".
        where = "WHERE plans && %(allowed)s::text[]"
        params["allowed"] = [plan.lower(), "all"]

    with connect() as conn:
        rows = conn.execute(sql.format(where=where), params).fetchall()

    return [
        RetrievedChunk(id=r[0], doc_title=r[1], section=r[2], plans=list(r[3]),
                       content=r[4], similarity=float(r[5]))
        for r in rows
    ]
