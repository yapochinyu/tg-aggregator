"""MODULE_CONTRACT: storage/vectors.py
PURPOSE: operations on the sqlite-vec vector tables (DESIGN §6, §9.4)
LINKS: storage.virtual.ddl_v1, retrieval.hybrid, DESIGN §9.4
KEYWORDS: vectors, sqlite-vec, cosine, knn, similarity, upsert, vec_posts, vec_pages, vec_cases
INVARIANTS: tables are vec_posts (post text), vec_pages (page title and gist), vec_cases (case registry);
    the metric is cosine; `knn` returns similarity (1 - distance), so config thresholds read naturally.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlite_vec import serialize_float32

VEC_TABLES: dict[str, str] = {
    "vec_posts": "post_id",
    "vec_pages": "page_id",
    "vec_cases": "case_id",
}


def _id_column(table: str) -> str:
    try:
        return VEC_TABLES[table]
    except KeyError as exc:  # table names are formatted into SQL, so only whitelisted names pass
        raise ValueError(f"Неизвестная векторная таблица: {table}") from exc


def upsert_vector(session: Session, table: str, row_id: int, vector: Sequence[float]) -> None:
    """PURPOSE: write or replace the vector of `row_id`.
    INVARIANTS: deletes the old row and inserts the new one in the caller's session; does not commit.
    """
    col = _id_column(table)
    session.execute(text(f"DELETE FROM {table} WHERE {col} = :id"), {"id": row_id})
    session.execute(
        text(f"INSERT INTO {table}({col}, embedding) VALUES (:id, :emb)"),
        {"id": row_id, "emb": serialize_float32(list(vector))},
    )


def delete_vector(session: Session, table: str, row_id: int) -> None:
    """PURPOSE: remove the vector of `row_id` (no-op when absent); does not commit."""
    col = _id_column(table)
    session.execute(text(f"DELETE FROM {table} WHERE {col} = :id"), {"id": row_id})


def get_vector(session: Session, table: str, row_id: int) -> list[float] | None:
    """PURPOSE: vector of `row_id` as a list of floats, or None when the row has no vector."""
    col = _id_column(table)
    blob = session.execute(text(f"SELECT embedding FROM {table} WHERE {col} = :id"), {"id": row_id}).scalar()
    if blob is None:
        return None
    return list(struct.unpack(f"{len(blob) // 4}f", blob))


def existing_ids(session: Session, table: str, ids: Iterable[int]) -> set[int]:
    """PURPOSE: which of `ids` already have a vector.
    INVARIANTS: returns an empty set without querying when `ids` is empty.
    """
    col = _id_column(table)
    id_list = list(ids)
    if not id_list:
        return set()
    placeholders = ",".join(str(int(i)) for i in id_list)
    rows = session.execute(text(f"SELECT {col} FROM {table} WHERE {col} IN ({placeholders})"))
    return {int(r[0]) for r in rows}


def knn(session: Session, table: str, vector: Sequence[float], k: int) -> list[tuple[int, float]]:
    """PURPOSE: the `k` rows nearest to `vector` by cosine similarity.

    Returns:
        List of `(id, similarity)` sorted by similarity, descending.
    """
    col = _id_column(table)
    rows = session.execute(
        text(f"SELECT {col}, distance FROM {table} WHERE embedding MATCH :emb AND k = :k ORDER BY distance"),
        {"emb": serialize_float32(list(vector)), "k": k},
    )
    return [(int(r[0]), 1.0 - float(r[1])) for r in rows]
