"""Endpoints de API para detecção de desperdício."""
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from typing import Optional
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


class WasteItemResponse(BaseModel):
    cloud: str
    resource_type: str
    resource_id: str
    resource_name: str
    region: str
    estimated_monthly_cost: float
    waste_reason: str
    days_idle: int
    recommendation: str
    tags: dict


@router.get("/", response_model=list[WasteItemResponse])
async def get_waste(
    cloud: Optional[str] = Query(default=None, description="AWS | Azure | OCI"),
    resource_type: Optional[str] = Query(default=None),
    min_cost: float = Query(default=0.0, description="Minimum monthly cost filter"),
    limit: int = Query(default=100, ge=1, le=500),
):
    """Retorna todos os recursos de desperdício detectados, ordenados por custo mensal."""
    try:
        from src.analyzers.waste_detector import get_all_cloud_waste

        df = get_all_cloud_waste()
        if df.empty:
            return []

        if cloud:
            df = df[df["cloud"].str.lower() == cloud.lower()]
        if resource_type:
            df = df[df["resource_type"] == resource_type]
        if min_cost > 0:
            df = df[df["estimated_monthly_cost"] >= min_cost]

        return [WasteItemResponse(**row.to_dict()) for _, row in df.head(limit).iterrows()]

    except Exception as e:
        logger.error(f"Detecção de desperdício falhou: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/summary")
async def get_waste_summary():
    """Retorna os totais de desperdício agregados por nuvem e tipo de recurso."""
    try:
        from src.analyzers.waste_detector import get_all_cloud_waste

        df = get_all_cloud_waste()
        if df.empty:
            return {"total_monthly_waste": 0.0, "total_items": 0, "by_cloud": {}, "by_type": {}}

        total = df["estimated_monthly_cost"].sum()

        by_cloud = (
            df.groupby("cloud")["estimated_monthly_cost"]
            .agg(["sum", "count"])
            .rename(columns={"sum": "monthly_cost", "count": "count"})
            .to_dict(orient="index")
        )

        by_type = (
            df.groupby("resource_type")["estimated_monthly_cost"]
            .agg(["sum", "count"])
            .rename(columns={"sum": "monthly_cost", "count": "count"})
            .to_dict(orient="index")
        )

        return {
            "total_monthly_waste": round(total, 2),
            "total_annual_waste": round(total * 12, 2),
            "total_items": len(df),
            "by_cloud": {k: {**v, "monthly_cost": round(v["monthly_cost"], 2)} for k, v in by_cloud.items()},
            "by_type": {k: {**v, "monthly_cost": round(v["monthly_cost"], 2)} for k, v in by_type.items()},
        }

    except Exception as e:
        logger.error(f"Resumo de desperdício falhou: {e}")
        raise HTTPException(status_code=500, detail=str(e))
