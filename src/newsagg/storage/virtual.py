"""MODULE_CONTRACT: storage/virtual.py
PURPOSE: virtual tables - FTS5 full-text indexes and sqlite-vec vectors, created by explicit DDL (DESIGN §6)
LINKS: DESIGN §6, storage.migrations.env, retrieval.hybrid.build_fts_query
KEYWORDS: fts5, vec0, virtual table, triggers, cosine, DDL, alembic, shadow tables
INVARIANTS: SQLAlchemy and Alembic autogenerate do not know these tables; migrations/env.py excludes them
    by name prefix (fts_, vec_), including their shadow tables.
RATIONALE: the initial migration applies ddl_v1, so ddl_v1 must not change; new DDL goes to a new
    function (for example ddl_v2) and a new migration.
"""

from __future__ import annotations

VIRTUAL_TABLE_PREFIXES = ("fts_", "vec_")

# unicode61 + remove_diacritics 2: case-insensitive, and the Russian letter yo matches ye.
# No Russian stemming: search builds prefix queries (retrieval.hybrid.build_fts_query).
_TOKENIZER = "tokenize = 'unicode61 remove_diacritics 2'"


def is_virtual_table_name(name: str) -> bool:
    """PURPOSE: True for any table name starting with fts_ or vec_.
    INVARIANTS: covers virtual tables and their shadow tables (e.g. vec_pages_chunks); a plain prefix check.
    """
    return name.startswith(VIRTUAL_TABLE_PREFIXES)


def ddl_v1(embedding_dim: int = 1024) -> list[str]:
    """PURPOSE: DDL of the initial schema's virtual tables - FTS5 indexes, their sync triggers, vec0 tables.
    INVARIANTS: ddl_v1 is frozen; new DDL goes to a new function (ddl_v2) and a new migration.
        Every statement uses IF NOT EXISTS, so applying it twice is safe;
        `embedding_dim` sets the vector size.
    RATIONALE: the FTS indexes are external-content: the text itself lives only in posts and pages, and the
        triggers keep the index in step on insert, delete and update of the watched columns.
    """
    return [
        # START_BLOCK: fts_posts
        # --- FTS over posts (external content: text is stored only in posts) ---
        f"CREATE VIRTUAL TABLE IF NOT EXISTS fts_posts USING fts5("
        f"text, content='posts', content_rowid='id', {_TOKENIZER})",
        """CREATE TRIGGER IF NOT EXISTS posts_fts_ai AFTER INSERT ON posts BEGIN
            INSERT INTO fts_posts(rowid, text) VALUES (new.id, new.text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS posts_fts_ad AFTER DELETE ON posts BEGIN
            INSERT INTO fts_posts(fts_posts, rowid, text) VALUES ('delete', old.id, old.text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS posts_fts_au AFTER UPDATE OF text ON posts BEGIN
            INSERT INTO fts_posts(fts_posts, rowid, text) VALUES ('delete', old.id, old.text);
            INSERT INTO fts_posts(rowid, text) VALUES (new.id, new.text);
        END""",
        # END_BLOCK: fts_posts
        # START_BLOCK: fts_pages
        # --- FTS over pages ---
        f"CREATE VIRTUAL TABLE IF NOT EXISTS fts_pages USING fts5("
        f"title, gist, analysis, content='pages', content_rowid='id', {_TOKENIZER})",
        """CREATE TRIGGER IF NOT EXISTS pages_fts_ai AFTER INSERT ON pages BEGIN
            INSERT INTO fts_pages(rowid, title, gist, analysis)
            VALUES (new.id, new.title, new.gist, new.analysis);
        END""",
        """CREATE TRIGGER IF NOT EXISTS pages_fts_ad AFTER DELETE ON pages BEGIN
            INSERT INTO fts_pages(fts_pages, rowid, title, gist, analysis)
            VALUES ('delete', old.id, old.title, old.gist, old.analysis);
        END""",
        """CREATE TRIGGER IF NOT EXISTS pages_fts_au AFTER UPDATE OF title, gist, analysis ON pages BEGIN
            INSERT INTO fts_pages(fts_pages, rowid, title, gist, analysis)
            VALUES ('delete', old.id, old.title, old.gist, old.analysis);
            INSERT INTO fts_pages(rowid, title, gist, analysis)
            VALUES (new.id, new.title, new.gist, new.analysis);
        END""",
        # END_BLOCK: fts_pages
        # START_BLOCK: vec_tables
        # --- Vectors (cosine distance: similarity = 1 - distance) ---
        f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_posts USING vec0("
        f"post_id integer primary key, embedding float[{embedding_dim}] distance_metric=cosine)",
        f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_pages USING vec0("
        f"page_id integer primary key, embedding float[{embedding_dim}] distance_metric=cosine)",
        f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_cases USING vec0("
        f"case_id integer primary key, embedding float[{embedding_dim}] distance_metric=cosine)",
        # END_BLOCK: vec_tables
    ]


def drop_ddl_v1() -> list[str]:
    """PURPOSE: reverse of `ddl_v1` - drops the sync triggers, then the FTS and vec0 tables."""
    return [
        "DROP TRIGGER IF EXISTS posts_fts_ai",
        "DROP TRIGGER IF EXISTS posts_fts_ad",
        "DROP TRIGGER IF EXISTS posts_fts_au",
        "DROP TRIGGER IF EXISTS pages_fts_ai",
        "DROP TRIGGER IF EXISTS pages_fts_ad",
        "DROP TRIGGER IF EXISTS pages_fts_au",
        "DROP TABLE IF EXISTS fts_posts",
        "DROP TABLE IF EXISTS fts_pages",
        "DROP TABLE IF EXISTS vec_posts",
        "DROP TABLE IF EXISTS vec_pages",
        "DROP TABLE IF EXISTS vec_cases",
    ]
