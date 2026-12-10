from fastapi import FastAPI
from fastapi.responses import JSONResponse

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

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_, exc: Exception):
        logger.exception("Unhandled exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error"}},
        )

    return app


app = create_app()
