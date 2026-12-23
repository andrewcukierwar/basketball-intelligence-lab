from fastapi import FastAPI
from loader import snapshot

app = FastAPI(title="BILL")


@app.get("/api/edition")
def edition() -> dict[str, object]:
    return snapshot()
