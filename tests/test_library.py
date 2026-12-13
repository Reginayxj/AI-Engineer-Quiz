"""Exercise the real login, query validation, FTS index and catalog."""
import threading

import pytest
from fastapi.testclient import TestClient

from keepstack import db
from keepstack.app import app
from keepstack.config import Config, config
from tests.harbor import MATCHES, SPECIAL, generate

FILTERS = {
    "q": ' "harb-()* ',
    "collection_id": 1,
    "media_type": "image",
    "tag": [" Approved ", "CAMPAIGN", "approved"],
    "exclude_tag": ["internal", "Draft", "DRAFT"],
}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("KEEPSTACK_DATA_DIR", str(tmp_path_factory.mktemp("launch")))
        patch.setenv("KEEPSTACK_AI_ENABLED", "false")
        patch.setenv("KEEPSTACK_OCR_ENABLED", "false")
        for key, value in vars(Config()).items():
            patch.setattr(config, key, value)
        patch.setattr(db, "_local", threading.local())
        generate()
        with TestClient(app) as session:
            auth = session.post("/api/auth/login", json={
                "username": config.admin_user, "password": config.admin_password,
            })
            session.headers["Authorization"] = "Bearer " + auth.json()["token"]
            yield session
        db.get_conn().close()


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
