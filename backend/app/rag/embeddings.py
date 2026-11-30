"""Turn text into embedding vectors with the Gemini embedding API.

Task types: Gemini embeds documents and questions slightly differently
(RETRIEVAL_DOCUMENT vs RETRIEVAL_QUERY), which improves search quality.
"""

import time

import httpx

from app.config import get_settings

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
MAX_BATCH = 100  # the batch endpoint accepts up to 100 texts per request


def _batch_request(texts: list[str], task_type: str) -> list[list[float]]:
    settings = get_settings()
    model = settings.embedding_model
    payload = {
        "requests": [
            {
                "model": f"models/{model}",
                "content": {"parts": [{"text": t}]},
                "taskType": task_type,
                "outputDimensionality": settings.embedding_dim,
            }
            for t in texts
        ]
    }
    url = f"{API_BASE}/models/{model}:batchEmbedContents"
    headers = {"x-goog-api-key": settings.gemini_api_key}

    # Retry with a growing wait if the free tier says "too many requests" (429).
    for attempt in range(4):
        response = httpx.post(url, json=payload, headers=headers, timeout=60)
        if response.status_code == 429 and attempt < 3:
            time.sleep(2 ** attempt * 5)
            continue
        if response.status_code != 200:
            raise RuntimeError(f"Embedding API error {response.status_code}: {response.text[:500]}")
        return [item["values"] for item in response.json()["embeddings"]]
    raise RuntimeError("Embedding API kept returning 429 (rate limit)")


def embed_texts(texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), MAX_BATCH):
        vectors.extend(_batch_request(texts[start:start + MAX_BATCH], task_type))
    return vectors


def embed_query(question: str) -> list[float]:
    return embed_texts([question], task_type="RETRIEVAL_QUERY")[0]
