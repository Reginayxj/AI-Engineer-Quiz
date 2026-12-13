"""Exercise the real login, query validation, FTS index and catalog."""
import csv
import io
import json
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from keepstack import ingest
from keepstack.app import app
from keepstack.config import config
from tests.harbor import MATCHES, SPECIAL, generate

FILTERS = {
    "q": ' "harb-()* ',
    "collection_id": 1,
    "media_type": "image",
    "tag": [" Approved ", "CAMPAIGN", "approved"],
    "exclude_tag": ["internal", "Draft", "DRAFT"],
}


@pytest.fixture(scope="module")
def client(isolated_catalog):
    generate()
    with TestClient(app) as session:
        auth = session.post("/api/auth/login", json={
            "username": config.admin_user, "password": config.admin_password,
        })
        assert auth.is_success
        session.headers["Authorization"] = "Bearer " + auth.json()["token"]
        yield session


def listing(client, **params):
    response = client.get("/api/assets", params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("sort", ["oldest", "newest"])
def test_combined_pages(client, sort):
    items = []
    for offset in range(0, MATCHES, 40):
        page = listing(client, **FILTERS, sort=sort, limit=40, offset=offset)
        assert page["total"] == MATCHES
        assert len(page["items"]) == min(40, MATCHES - offset)
        items.extend(page["items"])
    expected = sorted(range(MATCHES), key=lambda i: (i % 2, i), reverse=sort == "newest")
    assert [row["title"] for row in items] == [f"Harbor {i}" for i in expected]
    assert len({row["uuid"] for row in items}) == MATCHES
    exported = download(client, **FILTERS, sort=sort, limit=1, offset=3)
    assert [row["uuid"] for row in exported] == [row["uuid"] for row in items]
    assert exported[0]["description"] == '海边, "日出"\r\n第二行'
    assert exported[0]["filename"] == items[0]["filename"]
    assert json.loads(exported[0]["tags"]) == ["approved", "campaign"]
    assert listing(client, **FILTERS, offset=MATCHES)["items"] == []


def test_literal_filters(client):
    assert listing(client, q="   ")["total"] == MATCHES + 8
    assert listing(client, q='!"*()')["total"] == 0
    assert listing(client, tag="APPROVED", exclude_tag="approved")["total"] == 0
    assert listing(client, tag="camp")["total"] == 0
    assert listing(client, tag=SPECIAL)["total"] == 1
    assert listing(client, tag="approved", collection_id=1, q="forest")["total"] == 1
    assert listing(client, exclude_tag="approved")["total"] == 2


@pytest.mark.parametrize("params", [
    {"limit": -1}, {"limit": 0}, {"limit": 201}, {"limit": "abc"},
    {"offset": -1}, {"offset": 2**64}, {"collection_id": 0}, {"sort": "bogus"},
])
def test_invalid_parameters(client, params):
    assert client.get("/api/assets", params=params).status_code == 422


def download(client, **params):
    response = client.get("/api/assets/export.csv", params=params)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline=""))
    assert reader.fieldnames == ["uuid", "title", "description", "filename", "media_type",
                                 "tags", "created_at"]
    return list(reader)


@pytest.mark.parametrize("sort", ["name", "largest", "newest", "oldest"])
def test_without_keywords(client, sort):
    # Without a keyword or collection, include assets outside Launch too.
    params = {"tag": "approved", "exclude_tag": "internal", "sort": sort}
    first = listing(client, **params, limit=200)
    last = listing(client, **params, offset=200)
    assert first["total"] == last["total"] == MATCHES + 5
    assert [r["uuid"] for r in download(client, **params)] == [
        item["uuid"] for item in first["items"] + last["items"]
    ]


def test_export_boundaries(client):
    assert client.get("/api/assets/export.csv", headers={"Authorization": ""}).status_code == 401
    for path in ("/api/assets", "/api/assets/export.csv"):
        assert client.get(path, params={"status": "deleted"}).status_code == 422
    assert download(client, tag="internal", exclude_tag="INTERNAL") == []
    assert json.loads(download(client, tag=SPECIAL)[0]["tags"]) == [SPECIAL.lower()]


def test_reindex_after_edits(client):
    response = client.post("/api/assets", files={"files": ("extra.txt", b"edit fixture")})
    uuid = response.json()["created"][0]["uuid"]
    path = f"/api/assets/{uuid}"
    try:
        assert client.patch(path, json={"title": "Obsolete", "description": "Earlier"}).is_success
        assert listing(client, q="obsolete earlier")["total"] == 1
        # Cross the CSV buffer boundary within a quoted field.
        values = {"title": 'Updated, "新版"', "description": "Pier\n码头" + "!" * 66000}
        assert client.patch(path, json=values).is_success
        for old in ("obsolete", "earlier"):
            assert listing(client, q=old)["total"] == 0
            assert download(client, q=old) == []
        assert client.post(path + "/tags", json={"name": "Sunset/A"}).is_success
        params = {"q": "updated pier sunset", "tag": "SUNSET/a"}
        assert listing(client, **params)["items"][0]["uuid"] == uuid
        row, = download(client, **params)
        assert row["title"] == values["title"] and row["description"] == values["description"]
        assert json.loads(row["tags"]) == ["sunset/a"]
        assert client.delete(path + "/tags/" + quote("sunset/a", safe="")).is_success
        assert listing(client, q="sunset")["total"] == 0
        assert download(client, tag="sunset/a") == []
        assert json.loads(download(client, q="updated pier")[0]["tags"]) == []
    finally:
        assert client.delete(path).is_success


def test_collection_counts_only_active(client):
    launch, = client.get("/api/collections").json()["collections"]
    assert launch["asset_count"] == listing(client, collection_id=launch["id"])["total"] == MATCHES + 7


@pytest.mark.parametrize("name", [".", "..", "港口, + /?#%", "été & sea"])
def test_remove_literal_tag(client, name):
    uuid = listing(client, q="forest")["items"][0]["uuid"]
    path = f"/api/assets/{uuid}/tags"
    assert client.post(path, json={"name": name}).is_success
    assert listing(client, tag=name)["total"] == 1
    assert client.delete(path, params={"name": name}).is_success
    assert download(client, tag=name) == []
    assert listing(client, q="forest")["items"][0]["uuid"] == uuid


@pytest.mark.parametrize("operation", ["metadata", "add", "remove"])
def test_index_failure_rolls_back_catalog_and_search(client, monkeypatch, operation):
    before = download(client, q="forest")
    path = "/api/assets/" + before[0]["uuid"]
    write = ingest.write_fts

    def fail_after_write(conn, asset_id):
        write(conn, asset_id)
        raise RuntimeError("simulated index failure")

    monkeypatch.setattr(ingest, "write_fts", fail_after_write)
    with pytest.raises(RuntimeError, match="simulated index failure"):
        if operation == "metadata":
            client.patch(path, json={"title": "AfterFailure", "description": "Changed"})
        elif operation == "add":
            client.post(path + "/tags", json={"name": "AfterFailure"})
        else:
            client.delete(path + "/tags", params={"name": "approved"})

    assert download(client, q="forest approved", tag="approved") == before
    assert listing(client, q="AfterFailure")["total"] == 0
    assert download(client, tag="AfterFailure") == []
