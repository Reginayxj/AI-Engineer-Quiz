"""Search and discovery.

Three complementary modes over one catalog:

  * keyword  - FTS5 full-text across title, description, tags, metadata
  * filter   - faceted structured filters (media type, tag, status, dates)
  * semantic - embedding cosine ranking ("natural language" / more-like-this)

Facet counts describe the entire active library.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from itertools import groupby
from typing import Optional

from . import ai
from .db import get_conn

SORTS = {
    "newest": "a.created_at DESC, a.id DESC",
    "oldest": "a.created_at ASC, a.id ASC",
    "name": "a.title ASC, a.id ASC",
    "largest": "a.size DESC, a.id DESC",
}


def _fts_query(q: str) -> str:
    """Turn user text into a safe FTS5 prefix query."""
    terms = [t for t in "".join(c if c.isalnum() or c.isspace() else " " for c in q).split() if t]
    return " ".join(f'"{t}"*' for t in terms)


@dataclass(frozen=True)
class AssetQuery:
    source: str
    params: tuple
    order: str


def build_query(*, q: str = "", media_type: Optional[str] = None,
                collection_id: Optional[int] = None, tags=(), exclude_tags=(),
                sort: str = "newest") -> AssetQuery:
    """Keep placeholders in WHERE order and return at most one row per asset."""
    source = "FROM assets a"
    where = ["a.status = 'active'"]
    params = []
    if q.strip():
        terms = _fts_query(q)
        if terms:
            source += " JOIN asset_fts ON asset_fts.rowid = a.id"
            where.append("asset_fts MATCH ?")
            params.append(terms)
        else:
            where.append("0")  # punctuation alone cannot form a MATCH expression
    if media_type:
        where.append("a.media_type = ?")
        params.append(media_type)
    if collection_id is not None:
        where.append("""EXISTS (SELECT 1 FROM collection_assets ca
                         WHERE ca.asset_id = a.id AND ca.collection_id = ?)""")
        params.append(collection_id)

    for names, exclude in ((tags, False), (exclude_tags, True)):
        names = sorted({name.strip().lower() for name in names if name.strip()})
        if not names:
            continue
        placeholders = ",".join("?" for _ in names)
        matching = f"""FROM asset_tags at JOIN tags t ON t.id = at.tag_id
                       WHERE at.asset_id = a.id AND t.name IN ({placeholders})"""
        params.extend(names)
        if exclude:
            where.append(f"NOT EXISTS (SELECT 1 {matching})")
        else:
            # Unique tag names and (asset_id, tag_id) make COUNT exact.
            where.append(f"(SELECT COUNT(*) {matching}) = ?")
            params.append(len(names))

    return AssetQuery(source + " WHERE " + " AND ".join(where), tuple(params), SORTS[sort])


def page(query: AssetQuery, limit: int, offset: int) -> dict:
    conn = get_conn()
    total = conn.execute(f"SELECT COUNT(*) {query.source}", query.params).fetchone()[0]
    rows = conn.execute(
        f"SELECT a.* {query.source} ORDER BY {query.order} LIMIT ? OFFSET ?",
        (*query.params, limit, offset),
    )
    return {
        "total": total,
        "items": [_card(dict(r)) for r in rows],
        "facets": _facets("active"),
        "mode": "keyword",
    }


def export_csv(query: AssetQuery):
    """Stream all matches. The unique id tie-breaker keeps each asset's tags together."""
    rows = get_conn().execute(
        f"""WITH matches AS (
                SELECT a.id, a.uuid, a.title, a.description, a.filename, a.media_type,
                       a.created_at, a.size {query.source}
            )
            SELECT a.*, t.name AS tag FROM matches a
            LEFT JOIN asset_tags at ON at.asset_id = a.id
            LEFT JOIN tags t ON t.id = at.tag_id
            ORDER BY {query.order}, t.name""",
        query.params,
    )
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["uuid", "title", "description", "filename", "media_type", "tags", "created_at"])
    for _, group in groupby(rows, key=lambda row: row["id"]):
        asset = next(group)
        tags = [asset["tag"]] if asset["tag"] is not None else []
        tags.extend(row["tag"] for row in group)
        writer.writerow([asset["uuid"], asset["title"], asset["description"],
                         asset["filename"], asset["media_type"],
                         json.dumps(tags, ensure_ascii=False), asset["created_at"]])
        if buffer.tell() >= 65536:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()


def search(*, q: str = "", media_type: Optional[str] = None, tag: Optional[str] = None,
           collection_id: Optional[int] = None, sort: str = "newest", mode: str = "keyword",
           limit: int = 60, offset: int = 0) -> dict:
    """Convenience entry point for the original single-tag and semantic searches."""
    if mode == "semantic" and q.strip():
        return _semantic_search(q, media_type, "active", limit, offset)
    query = build_query(q=q, media_type=media_type, tags=[tag] if tag else [],
                        collection_id=collection_id, sort=sort)
    return page(query, limit, offset)


def _semantic_search(q, media_type, status, limit, offset) -> dict:
    conn = get_conn()
    qvec = ai.embed(q)
    where = ["status = ?", "embedding IS NOT NULL"]
    params: list = [status]
    if media_type:
        where.append("media_type = ?")
        params.append(media_type)
    rows = conn.execute(
        f"SELECT * FROM assets WHERE {' AND '.join(where)}", params
    ).fetchall()
    scored = []
    for r in rows:
        score = ai.cosine(qvec, ai.unpack_embedding(r["embedding"]))
        scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    page = scored[offset:offset + limit]
    items = []
    for score, r in page:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        items.append(card)
    return {"total": len(scored), "items": items, "facets": _facets(status), "mode": "semantic"}


def more_like(asset_id: int, limit: int = 12) -> list[dict]:
    conn = get_conn()
    base = conn.execute("SELECT embedding FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not base or not base["embedding"]:
        return []
    bvec = ai.unpack_embedding(base["embedding"])
    rows = conn.execute(
        "SELECT * FROM assets WHERE id != ? AND status = 'active' AND embedding IS NOT NULL",
        (asset_id,),
    ).fetchall()
    scored = [(ai.cosine(bvec, ai.unpack_embedding(r["embedding"])), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, r in scored[:limit]:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        out.append(card)
    return out


def _facets(status: str) -> dict:
    conn = get_conn()
    media = conn.execute(
        "SELECT media_type, COUNT(*) c FROM assets WHERE status = ? GROUP BY media_type ORDER BY c DESC",
        (status,),
    ).fetchall()
    tags = conn.execute(
        """SELECT t.name, COUNT(*) c FROM tags t
           JOIN asset_tags at ON at.tag_id = t.id
           JOIN assets a ON a.id = at.asset_id AND a.status = ?
           GROUP BY t.name ORDER BY c DESC LIMIT 25""",
        (status,),
    ).fetchall()
    return {
        "media_types": [{"value": r["media_type"], "count": r["c"]} for r in media],
        "tags": [{"value": r["name"], "count": r["c"]} for r in tags],
    }


def _card(a: dict) -> dict:
    """Compact asset representation for grid/list views."""
    return {
        "id": a["id"],
        "uuid": a["uuid"],
        "title": a["title"],
        "filename": a["filename"],
        "media_type": a["media_type"],
        "mime_type": a["mime_type"],
        "ext": a["ext"],
        "size": a["size"],
        "width": a["width"],
        "height": a["height"],
        "alt_text": a["alt_text"],
        "status": a["status"],
        "created_at": a["created_at"],
    }
