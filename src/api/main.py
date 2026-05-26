"""Aplicação FastAPI para a API REST do FinOps Cloud Optimizer."""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import logging
import time
import os

from src.api.routers import costs, recommendations, waste, anomalies

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("FinOps API iniciando")
    yield
    logger.info("FinOps API encerrando")


app = FastAPI(
    title="FinOps Cloud Optimizer API",
    description=(
        "Plataforma de otimização de custos multi-nuvem. "
        "Coleta dados de gasto do Azure, AWS e Oracle Cloud, "
        "detecta anomalias, identifica desperdícios e apresenta recomendações priorizadas de economia."
    ),
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    contact={
        "name": "Leandro Oliveira Moraes",
        "url": "https://linkedin.com/in/leandro-oliveira-26b14768",
    },
    license_info={"name": "MIT"},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    duration_ms = (time.time() - start) * 1000
    logger.info(f"{request.method} {request.url.path} → {response.status_code} ({duration_ms:.0f}ms)")
    return response


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Exceção não tratada: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "error": str(exc)},
    )


app.include_router(costs.router, prefix="/api/v1/costs", tags=["Costs"])
app.include_router(recommendations.router, prefix="/api/v1/recommendations", tags=["Recommendations"])
app.include_router(waste.router, prefix="/api/v1/waste", tags=["Waste"])
app.include_router(anomalies.router, prefix="/api/v1/anomalies", tags=["Anomalies"])


@app.get("/", tags=["Health"])
async def root():
    return {
        "service": "FinOps Cloud Optimizer",
        "version": "1.0.0",
        "status": "healthy",
        "docs": "/docs",
    }


@app.get("/health", tags=["Health"])
async def health():
    return {"status": "ok", "timestamp": time.time()}


@app.get("/metrics", tags=["Health"])
async def metrics():
    """Endpoint de métricas compatível com Prometheus (stub)."""
    return {
        "api_requests_total": 0,
        "recommendations_generated_total": 0,
        "waste_detected_usd": 0.0,
        "anomalies_detected_total": 0,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "src.api.main:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8000)),
        reload=os.environ.get("ENV", "production") == "development",
        log_level="info",
    )
