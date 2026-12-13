"""Generate a fresh catalog for the search and export acceptance scenario."""
import io

from PIL import Image, ImageDraw

from keepstack import ingest
from keepstack.config import config
from keepstack.db import init_db, transaction

MATCHES = 205
SPECIAL = '港口, "A" & B/C'


def generate():
    if config.db_path.exists():
        raise RuntimeError("Choose an unused KEEPSTACK_DATA_DIR for this fixture")
    init_db()
    with transaction() as conn:
        conn.execute("""INSERT INTO collections (uuid, name, created_at)
                        VALUES ('launch', 'Launch', '2026-01-01')""")

    def add(i, *, tags=("approved", "campaign"), title="Harbor", status="active",
            member=True, document=False):
        buf = io.BytesIO()
        if document:
            buf.write(b"Fixture document")
            filename = "brief.txt"
        else:
            image = Image.new("RGB", (180, 100), (30, 70 + i % 130, i % 256))
            ImageDraw.Draw(image).text((90, 50), f"Asset {i}", anchor="mm", fill="white")
            image.save(buf, "PNG")
            filename = f"照片,{i}.png"
        buf.seek(0)
        asset = ingest.ingest_stream(buf, filename, title=f"{title} {i}", run_ai=False)
        aid = asset["id"]
        # Interleave two dates so that sorting by id alone also fails.
        date = f"2026-01-0{1 + i % 2}T12:00:00+00:00"
        with transaction() as conn:
            conn.execute("UPDATE assets SET created_at=?, status=?, description=? WHERE id=?",
                         (date, status, '海边, "日出"\r\n第二行', aid))
            ingest._set_tags(conn, aid, [(t, 1.0) for t in tags], "manual")
            if member:
                conn.execute("INSERT INTO collection_assets (collection_id, asset_id) VALUES (1, ?)", (aid,))
        ingest.reindex_fts(aid)

    for i in range(MATCHES):
        add(i)
    add(300, tags=("approved", "campaign", "internal"))
    add(301, tags=("approved", "campaign", "draft"))
    add(302, tags=("approved", "campaigns"))
    add(303, tags=("campaign",))
    add(304, status="deleted")
    add(305, member=False)
    add(306, title="Forest")
    add(307, document=True)
    add(308, title="Original", tags=(SPECIAL,))


if __name__ == "__main__":
    generate()
    print(f"Created Launch fixture in {config.data_dir}")
