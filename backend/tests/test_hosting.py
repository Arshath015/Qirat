from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def app_for(tmp_path, **extra):
    return create_app(Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'h.db'}",
                               media_dir=str(tmp_path / "media"), **extra))


def test_demo_seed_fills_an_empty_database_once(tmp_path):
    auth = {"Authorization": "Bearer dev-token"}
    first = TestClient(app_for(tmp_path, demo_seed=True)).get("/api/jeweller/rates", headers=auth)
    again = TestClient(app_for(tmp_path, demo_seed=True)).get("/api/jeweller/rates", headers=auth)
    assert first.status_code == 200 and "480" in first.text
    assert first.json() == again.json()


def test_the_frontend_is_served_without_hiding_the_api(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<title>Qirat</title>")
    (site / "logo.txt").write_text("logo")
    (tmp_path / "secret.txt").write_text("secret")
    client = TestClient(app_for(tmp_path, static_dir=str(site)))
    assert "<title>Qirat</title>" in client.get("/").text
    assert "<title>Qirat</title>" in client.get("/jeweller/approvals").text
    assert client.get("/logo.txt").text == "logo"
    assert "secret" not in client.get("/%2e%2e/secret.txt").text
    assert client.get("/api/nothing").status_code == 404
    assert client.get("/api/health").json()["status"] == "ok"


def test_one_client_cannot_flood_the_chat(tmp_path):
    client = TestClient(app_for(tmp_path, demo_seed=True, rate_limit_per_minute=2))
    codes = [client.post("/api/cases", data={"text": "hello"}).status_code for _ in range(3)]
    assert codes[:2] == [200, 200] and codes[2] == 429
    other = client.post("/api/cases", data={"text": "hello"}, headers={"x-forwarded-for": "203.0.113.9"})
    assert other.status_code == 200
