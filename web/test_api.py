from api import app
from fastapi.testclient import TestClient


def test_edition() -> None:
    client = TestClient(app)
    data = client.get("/api/edition").json()
    assert data["source"] == "Synthetic fixtures"
    assert len(data["record"]["rows"]) == 2
    assert data["forecasts"]
    for p in data["players"]:
        assert len(p["history"]) == 30
        assert p["history"][-1] == p["impact"] == round(p["offense"] + p["defense"], 1)
    assert client.post("/api/edition").status_code == 405
