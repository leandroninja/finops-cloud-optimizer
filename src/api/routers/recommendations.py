"""Endpoints de API para recomendações."""
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from datetime import datetime
from typing import Optional
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


class RecommendationResponse(BaseModel):
    id: str
    category: str
    cloud: str
    title: str
    description: str
    estimated_monthly_savings: float
    estimated_annual_savings: float
    effort: str
    risk: str
    priority_score: float
    resource_id: Optional[str]
    resource_name: Optional[str]
    action_steps: list[str]


@router.get("/", response_model=list[RecommendationResponse])
async def get_recommendations(
    category: Optional[str] = Query(default=None, description="WASTE | RIGHTSIZING | RESERVED_INSTANCE | ANOMALY"),
    cloud: Optional[str] = Query(default=None, description="AWS | Azure | OCI"),
    min_savings: float = Query(default=0, description="Minimum monthly savings filter"),
    effort: Optional[str] = Query(default=None, description="LOW | MEDIUM | HIGH"),
    limit: int = Query(default=50, ge=1, le=200),
):
    """Retorna recomendações de otimização de custo priorizadas."""
    try:
        from src.recommendations.recommendation_engine import RecommendationEngine
        from src.analyzers.waste_detector import get_all_cloud_waste

        waste_df = get_all_cloud_waste()
        waste_items = []
        if not waste_df.empty:
            from src.analyzers.waste_detector import WasteItem
            for _, row in waste_df.iterrows():
                waste_items.append(WasteItem(**{k: row[k] for k in row.index}))

        engine = RecommendationEngine(min_monthly_savings=min_savings)
        recs = engine.generate_all(waste_items=waste_items)

        if category:
            recs = [r for r in recs if r.category == category.upper()]
        if cloud:
            recs = [r for r in recs if r.cloud.lower() == cloud.lower()]
        if effort:
            recs = [r for r in recs if r.effort == effort.upper()]

        return [
            RecommendationResponse(
                id=r.id,
                category=r.category,
                cloud=r.cloud,
                title=r.title,
                description=r.description,
                estimated_monthly_savings=r.estimated_monthly_savings,
                estimated_annual_savings=r.estimated_annual_savings,
                effort=r.effort,
                risk=r.risk,
                priority_score=r.priority_score,
                resource_id=r.resource_id,
                resource_name=r.resource_name,
                action_steps=r.action_steps,
            )
            for r in recs[:limit]
        ]

    except Exception as e:
        logger.error(f"Falha ao obter recomendações: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/summary")
async def get_recommendations_summary():
    """Retorna o potencial de economia agregado por categoria."""
    try:
        from src.recommendations.recommendation_engine import RecommendationEngine
        from src.analyzers.waste_detector import get_all_cloud_waste

        waste_df = get_all_cloud_waste()
        waste_items = []
        if not waste_df.empty:
            from src.analyzers.waste_detector import WasteItem
            for _, row in waste_df.iterrows():
                waste_items.append(WasteItem(**{k: row[k] for k in row.index}))

        engine = RecommendationEngine()
        recs = engine.generate_all(waste_items=waste_items)

        by_category: dict[str, dict] = {}
        for r in recs:
            cat = r.category
            if cat not in by_category:
                by_category[cat] = {"count": 0, "monthly_savings": 0.0, "annual_savings": 0.0}
            by_category[cat]["count"] += 1
            by_category[cat]["monthly_savings"] += r.estimated_monthly_savings
            by_category[cat]["annual_savings"] += r.estimated_annual_savings

        total_monthly = sum(v["monthly_savings"] for v in by_category.values())
        return {
            "total_recommendations": len(recs),
            "total_monthly_savings": round(total_monthly, 2),
            "total_annual_savings": round(total_monthly * 12, 2),
            "by_category": {
                k: {**v, "monthly_savings": round(v["monthly_savings"], 2)}
                for k, v in by_category.items()
            },
            "generated_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        logger.error(f"Falha ao obter resumo de recomendações: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{recommendation_id}")
async def get_recommendation(recommendation_id: str):
    """Retorna os detalhes de uma recomendação específica."""
    raise HTTPException(status_code=404, detail=f"Recomendação {recommendation_id} não encontrada")
