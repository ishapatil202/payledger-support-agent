"""Split the policy documents into chunks for retrieval.

Chunking choice: one chunk per "## " section.
- Every section in our documents is short (about 40-150 words) and covers one rule,
  so a section is already a complete, self-contained answer unit.
- Each section has an "**Applies to:**" line, so every chunk carries plan labels.
  These labels power plan-aware search (a Starter customer never gets Enterprise rules).
- The document title and section title are added at the top of each chunk's text
  ("contextual header"), so a short section like "Starter corrections" still says
  which topic it belongs to when it is embedded.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PLAN_NAMES = {"starter", "business", "enterprise"}


@dataclass
class Chunk:
    id: str            # stable ID, e.g. "03_paycheck_corrections#starter-corrections"
    doc_id: str        # file name without extension
    doc_title: str     # "# " heading of the document
    section: str       # "## " heading of the section
    plans: list[str]   # e.g. ["starter"] or ["all"]
    text: str          # what gets embedded and shown to the model
    content_hash: str  # lets ingestion skip chunks that did not change


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _parse_plans(line: str) -> list[str]:
    """'**Applies to:** Starter, Business' -> ['starter', 'business']; 'All plans' -> ['all']."""
    value = line.split(":", 1)[1].replace("*", "").strip().lower()
    if value.startswith("all"):
        return ["all"]
    plans = [p.strip() for p in value.split(",")]
    unknown = [p for p in plans if p not in PLAN_NAMES]
    if unknown:
        raise ValueError(f"Unknown plan name(s) in Applies to line: {unknown}")
    return plans


def chunk_document(path: Path) -> list[Chunk]:
    doc_id = path.stem
    lines = path.read_text(encoding="utf-8").splitlines()

    doc_title = next((l[2:].strip() for l in lines if l.startswith("# ")), doc_id)
    chunks: list[Chunk] = []
    section, plans, body = None, None, []

    def flush():
        if section is None:
            return
        if plans is None:
            raise ValueError(f"{path.name} / '{section}' has no 'Applies to' line")
        content = "\n".join(body).strip()
        text = f"{doc_title} — {section}\n{content}"
        chunks.append(
            Chunk(
                id=f"{doc_id}#{_slug(section)}",
                doc_id=doc_id,
                doc_title=doc_title,
                section=section,
                plans=plans,
                text=text,
                content_hash=hashlib.sha256(text.encode()).hexdigest(),
            )
        )

    for line in lines:
        if line.startswith("## "):
            flush()
            section, plans, body = line[3:].strip(), None, []
        elif section is not None and line.startswith("**Applies to:**"):
            plans = _parse_plans(line)
        elif section is not None:
            body.append(line)
    flush()
    return chunks


def chunk_knowledge_base(folder: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(folder.glob("*.md")):
        chunks.extend(chunk_document(path))
    return chunks
