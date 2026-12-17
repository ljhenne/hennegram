from fastapi import FastAPI

app = FastAPI(title="Hennegram")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
