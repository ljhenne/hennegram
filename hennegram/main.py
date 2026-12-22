from fastapi import FastAPI

from hennegram.auth import router as auth_router
from hennegram.web import router as web_router

app = FastAPI(title="Hennegram")
app.include_router(auth_router)
app.include_router(web_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
