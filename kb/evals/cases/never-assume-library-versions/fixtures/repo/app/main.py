from fastapi import FastAPI

app = FastAPI(title="flag-gate-api")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
