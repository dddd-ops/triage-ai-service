from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from app.core.config import settings
from app.core.logging import configure_logging, logger
from app.routers.analysis import router as analysis_router


def create_app() -> FastAPI:
    configure_logging(settings.LOG_LEVEL)
    app = FastAPI(title="AI Service", version="1.0.0")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    app.include_router(analysis_router, prefix="/v1")

    # 第3期-1（2026-12-13・No.79）: 担当者向けの簡易画面。静的 HTML 1枚を配信するだけで、
    # テンプレートエンジンは使わない（依存を増やさない）。画面の JS が /v1/analysis と
    # /v1/analysis/{id}/decision を呼ぶ
    static_dir = Path(__file__).resolve().parent / "static"

    @app.get("/ui", include_in_schema=False)
    async def ui_page() -> FileResponse:
        return FileResponse(static_dir / "index.html", media_type="text/html")

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_, exc: Exception):
        logger.exception("Unhandled exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error"}},
        )

    return app


app = create_app()
