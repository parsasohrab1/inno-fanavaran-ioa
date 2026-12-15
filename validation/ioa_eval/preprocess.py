"""Clean CSB investigation records and build query/document pairs."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

PREAMBLE_PATTERNS = [
    re.compile(
        r"^(The CSB'?s? final report[^.]*\.\s*)+",
        re.I,
    ),
    re.compile(
        r"^(The final report on this investigation was approved[^.]*\.\s*)+",
        re.I,
    ),
    re.compile(
        r"^(The Board approved its final report[^.]*\.\s*)+",
        re.I,
    ),
    re.compile(
        r"^Final Reports?\b.*?(?=\bOn\b|\bAt\b|\bA\b)",
        re.I,
    ),
]

BAD_TYPES = {"", "Investigation Status:"}


@dataclass
class IncidentDoc:
    id: str
    name: str
    url: str
    accident_type: str
    location: str
    occurred_on: str
    occurred_year: int | None
    narrative: str
    query: str
    document: str
    index_document: str
    char_len: int


def clean_narrative(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    # Drop trailing download chrome
    t = re.split(r"\bFinal Reports?\b", t, maxsplit=1)[0].strip()
    t = re.split(r"\bDownloads?\b", t, maxsplit=1)[0].strip()
    for pat in PREAMBLE_PATTERNS:
        t = pat.sub("", t).strip()
    # Prefer starting at first "On <date>" / "At approximately"
    m = re.search(
        r"\b((?:On|At approximately|At about|During|A series of)\b.+)$",
        t,
        re.I,
    )
    if m and len(m.group(1)) >= 120:
        t = m.group(1).strip()
    return re.sub(r"\s+", " ", t).strip()


def parse_year(occurred_on: str) -> int | None:
    m = re.search(r"(19|20)\d{2}", occurred_on or "")
    return int(m.group(0)) if m else None


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if len(p.strip()) > 20]


def mask_entities(text: str, facility_name: str = "") -> str:
    """Operator-style anonymisation so retrieval cannot rely on exact facility names."""
    t = text
    # Remove multi-token facility name fragments (longest first)
    tokens = [w for w in re.split(r"[^A-Za-z0-9]+", facility_name) if len(w) > 2]
    for tok in sorted(set(tokens), key=len, reverse=True):
        t = re.sub(rf"\b{re.escape(tok)}\b", "the facility", t, flags=re.I)
    t = re.sub(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", "<date>", t)
    t = re.sub(r"\b(19|20)\d{2}\b", "<year>", t)
    t = re.sub(r"(?i)\bthe facility(?:\s+the facility)+\b", "the facility", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def make_query(narrative: str, name: str) -> str:
    sents = sentences(narrative)
    if not sents:
        return "Operator shift briefing request related to an industrial process incident"
    # Operator-style briefing query: first 1–2 narrative sentences, entities masked
    q = " ".join(sents[:2])
    return mask_entities(q, name)


def held_out_index_document(name: str, atype: str, location: str, narrative: str, query_raw_sents: list[str]) -> str:
    """Index text with the query sentences removed to avoid trivial lexical self-match."""
    remaining = narrative
    for s in query_raw_sents:
        remaining = remaining.replace(s, " ")
    remaining = re.sub(r"\s+", " ", remaining).strip()
    if len(remaining) < 80:
        # Fall back to second half of narrative
        mid = max(40, len(narrative) // 2)
        remaining = narrative[mid:].strip()
    return (
        f"Investigation record. "
        f"Accident type: {atype}. "
        f"Location: {location or 'unknown'}. "
        f"Narrative continuation: {remaining}"
    )


def load_raw_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def build_docs(rows: Iterable[dict]) -> list[IncidentDoc]:
    docs: list[IncidentDoc] = []
    for r in rows:
        narrative = clean_narrative(r.get("description") or "")
        if len(narrative) < 120:
            continue
        atype = (r.get("accident_type") or "").strip()
        if atype in BAD_TYPES:
            atype = "Unspecified"
        sents = sentences(narrative)
        query = make_query(narrative, r["name"])
        document = (
            f"Investigation: {r['name']}. "
            f"Accident type: {atype}. "
            f"Location: {r.get('location') or 'unknown'}. "
            f"Narrative: {narrative}"
        )
        index_document = held_out_index_document(
            r["name"],
            atype,
            r.get("location") or "",
            narrative,
            sents[:2],
        )
        docs.append(
            IncidentDoc(
                id=str(r["id"]),
                name=r["name"],
                url=r.get("url") or "",
                accident_type=atype,
                location=r.get("location") or "",
                occurred_on=r.get("occurred_on") or "",
                occurred_year=parse_year(r.get("occurred_on") or ""),
                narrative=narrative,
                query=query,
                document=document,
                index_document=index_document,
                char_len=len(narrative),
            )
        )
    return docs


def write_docs(docs: list[IncidentDoc], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(asdict(d), ensure_ascii=False) + "\n")


def temporal_split(
    docs: list[IncidentDoc], cutoff_year: int = 2015
) -> tuple[list[IncidentDoc], list[IncidentDoc]]:
    """Older incidents for calibration; newer for external temporal test."""
    train, test = [], []
    for d in docs:
        if d.occurred_year is None:
            train.append(d)
        elif d.occurred_year < cutoff_year:
            train.append(d)
        else:
            test.append(d)
    return train, test
