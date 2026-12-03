"""Trusted, read-only application under test. Only the worker imports this app."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/broken-health")
def broken_health():
    # Intentional defect: the demo contract requires 200, implementation returns 503.
    return JSONResponse(status_code=503, content={"status": "unavailable"})
