from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from hennegram.auth import router as auth_router
from hennegram.web import STATIC_DIR
from hennegram.web import router as web_router

app = FastAPI(title="Hennegram")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(auth_router)
app.include_router(web_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
