"""Local microbenchmark: python -m tests.benchmark. Never open the user database."""
import sqlite3
import time
import tracemalloc
from statistics import median
from unittest.mock import patch

from keepstack import db, search


def populate(conn, size):
    conn.executescript(db.SCHEMA)
    conn.executemany(
        """INSERT INTO assets
           (id, uuid, sha256, filename, title, description, media_type, storage_key, created_at, updated_at)
           VALUES (?, ?, 'dummy', '港口.png', 'Harbor', 'Harbor launch', 'image', 'dummy', ?, ?)""",
        ((i, f"asset-{i:08}", f"2026-01-{i % 10 + 1:02}", "2026-02-01") for i in range(1, size + 1)),
    )
    conn.executescript("""
        INSERT INTO asset_fts(rowid,title) SELECT id,title FROM assets;
        INSERT INTO collections(id,uuid,name,created_at) VALUES(1,'launch','Launch','2026-01-01');
        INSERT INTO collection_assets(collection_id,asset_id) SELECT 1,id FROM assets;
        INSERT INTO tags(id,name) VALUES(1,'approved'),(2,'campaign'),(3,'internal');
        INSERT INTO asset_tags(asset_id,tag_id) SELECT id,1 FROM assets;
        INSERT INTO asset_tags(asset_id,tag_id) SELECT id,2 FROM assets;
        INSERT INTO asset_tags(asset_id,tag_id) SELECT id,3 FROM assets WHERE id % 5 = 0;
        ANALYZE;
    """)


def measure(fn):
    fn()
    samples = []
    for _ in range(5):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    return round(median(samples), 1)


def main():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    populate(conn, 10_000)
    query = search.build_query(q="harbor", collection_id=1, media_type="image",
                               tags=["approved", "campaign"], exclude_tags=["internal"])

    def stream():
        return sum(len(chunk.encode()) for chunk in search.export_csv(query))

    with patch.object(search, "get_conn", return_value=conn):
        assert search.page(query, 12, 0)["total"] == 8000
        print("SQLite", sqlite3.sqlite_version, "median ms (warm)")
        for offset in (0, 7992):
            print("page", offset, measure(lambda: search.page(query, 12, offset)))
        print("CSV", measure(stream))
        tracemalloc.start()
        size = stream()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print("CSV bytes", size, "Python peak bytes", peak)
        for row in conn.execute(
            f"EXPLAIN QUERY PLAN SELECT a.* {query.source} ORDER BY {query.order} LIMIT 12",
            query.params,
        ):
            print(row["detail"])
    conn.close()


if __name__ == "__main__":
    main()
