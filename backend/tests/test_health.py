from fastapi.testclient import TestClient
from backend.app.main import app

def test_liveness() -> None:
    response = TestClient(app).get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

def test_meta_is_versioned() -> None:
    response = TestClient(app).get("/api/v1/meta")
    assert response.status_code == 200
    assert response.json()["status"] == "foundation"
    assert response.json()["version"] == "0.1.2"
