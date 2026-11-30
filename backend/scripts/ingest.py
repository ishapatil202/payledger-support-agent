"""Load the knowledge base into Neon: chunk -> embed -> store.

Run from the backend folder:  python -m scripts.ingest
Safe to run many times: unchanged chunks are skipped (same content hash),
changed chunks are re-embedded, and chunks deleted from the docs are removed.
"""

from app.config import REPO_ROOT, get_settings
from app.db import connect, init_schema, to_vector_literal
from app.rag.chunker import chunk_knowledge_base
from app.rag.embeddings import embed_texts


def main() -> None:
    settings = get_settings()
    chunks = chunk_knowledge_base(REPO_ROOT / "knowledge_base")
    print(f"Chunked {len(chunks)} sections from knowledge_base/")

    with connect() as conn:
        init_schema(conn, settings.embedding_dim)
        existing = dict(conn.execute("SELECT id, content_hash FROM policy_chunks").fetchall())

        to_embed = [c for c in chunks if existing.get(c.id) != c.content_hash]
        print(f"{len(chunks) - len(to_embed)} unchanged, {len(to_embed)} to embed")

        if to_embed:
            vectors = embed_texts([c.text for c in to_embed])
            for chunk, vector in zip(to_embed, vectors):
                conn.execute(
                    """
                    INSERT INTO policy_chunks
                        (id, doc_id, doc_title, section, plans, content, content_hash, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)
                    ON CONFLICT (id) DO UPDATE SET
                        doc_id = EXCLUDED.doc_id, doc_title = EXCLUDED.doc_title,
                        section = EXCLUDED.section, plans = EXCLUDED.plans,
                        content = EXCLUDED.content, content_hash = EXCLUDED.content_hash,
                        embedding = EXCLUDED.embedding, updated_at = now()
                    """,
                    (chunk.id, chunk.doc_id, chunk.doc_title, chunk.section, chunk.plans,
                     chunk.text, chunk.content_hash, to_vector_literal(vector)),
                )

        stale = set(existing) - {c.id for c in chunks}
        if stale:
            conn.execute("DELETE FROM policy_chunks WHERE id = ANY(%s)", (list(stale),))
            print(f"Removed {len(stale)} chunks no longer in the docs")

        conn.commit()
        total = conn.execute("SELECT count(*) FROM policy_chunks").fetchone()[0]

    print(f"Done. policy_chunks now holds {total} chunks "
          f"({settings.embedding_model}, {settings.embedding_dim} dimensions).")


if __name__ == "__main__":
    main()
