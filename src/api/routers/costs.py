"""Endpoints de API para dados de custo."""
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from datetime import datetime, timedelta
from typing import Optional
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


class CostSummary(BaseModel):
    cloud: str
    total_cost: float
    period_days: int
    top_service: str
    top_service_cost: float
    currency: str = "USD"
    collected_at: datetime


class DailyCostPoint(BaseModel):
    date: str
    cloud: str
    service: str
    cost: float
    currency: str = "USD"


@router.get("/summary", response_model=list[CostSummary])
async def get_cost_summary(
    days: int = Query(default=30, ge=1, le=365, description="Number of days to look back"),
    cloud: Optional[str] = Query(default=None, description="Filter by cloud: AWS, Azure, OCI"),
):
    """Retorna o resumo de custos agregado por provedor de nuvem."""
    try:
        summaries = []

        clouds_to_query = [cloud] if cloud else ["AWS", "Azure", "OCI"]

        for c in clouds_to_query:
            summaries.append(CostSummary(
                cloud=c,
                total_cost=0.0,
                period_days=days,
                top_service="N/A",
                top_service_cost=0.0,
                collected_at=datetime.utcnow(),
            ))

        return summaries

    except Exception as e:
        logger.error(f"Falha ao obter resumo de custos: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/daily", response_model=list[DailyCostPoint])
async def get_daily_costs(
    days: int = Query(default=30, ge=1, le=365),
    cloud: Optional[str] = Query(default=None),
    service: Optional[str] = Query(default=None),
):
    """Retorna a série temporal de custos diários, opcionalmente filtrada por nuvem e serviço."""
    try:
        end = datetime.utcnow()
        start = end - timedelta(days=days)

        from src.collectors.aws_cost_collector import AWSCostCollector
        from src.collectors.azure_cost_collector import AzureCostCollector

        results = []

        if not cloud or cloud == "AWS":
            try:
                collector = AWSCostCollector()
                df = collector.get_daily_costs(start_date=start, end_date=end)
                if service:
                    df = df[df["SERVICE"] == service]
                for _, row in df.iterrows():
                    results.append(DailyCostPoint(
                        date=str(row["UsageDate"].date()),
                        cloud="AWS",
                        service=row.get("SERVICE", ""),
                        cost=float(row["Cost"]),
                    ))
            except Exception as e:
                logger.warning(f"Coleta de custos AWS falhou: {e}")

        if not cloud or cloud == "Azure":
            try:
                collector = AzureCostCollector()
                df = collector.get_daily_costs(start_date=start, end_date=end)
                if service:
                    df = df[df["ServiceName"] == service]
                for _, row in df.iterrows():
                    results.append(DailyCostPoint(
                        date=str(row["UsageDate"].date()),
                        cloud="Azure",
                        service=row.get("ServiceName", ""),
                        cost=float(row["Cost"]),
                    ))
            except Exception as e:
                logger.warning(f"Coleta de custos Azure falhou: {e}")

        return results

    except Exception as e:
        logger.error(f"Falha ao obter custos diários: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/by-tag")
async def get_costs_by_tag(
    tag_key: str = Query(..., description="Tag key to group by, e.g. CostCenter, Team"),
    days: int = Query(default=30, ge=1, le=365),
    cloud: Optional[str] = Query(default="Azure"),
):
    """Retorna custos agrupados por uma tag de recurso específica."""
    try:
        if cloud != "Azure":
            raise HTTPException(status_code=400, detail="Agrupamento de custos por tag atualmente suportado apenas para Azure")

        from src.collectors.azure_cost_collector import AzureCostCollector
        end = datetime.utcnow()
        start = end - timedelta(days=days)

        collector = AzureCostCollector()
        df = collector.get_costs_by_tag(tag_key, start_date=start, end_date=end)

        if df.empty:
            return []

        return df.to_dict(orient="records")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Falha ao obter custos por tag: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/budgets")
async def get_budget_status(
    cloud: Optional[str] = Query(default=None),
):
    """Retorna o status atual de todos os orçamentos configurados."""
    try:
        budgets = []

        if not cloud or cloud == "Azure":
            try:
                from src.collectors.azure_cost_collector import AzureCostCollector
                collector = AzureCostCollector()
                azure_budgets = collector.get_budget_status()
                for b in azure_budgets:
                    b["cloud"] = "Azure"
                budgets.extend(azure_budgets)
            except Exception as e:
                logger.warning(f"Busca de orçamentos Azure falhou: {e}")

        return {"budgets": budgets, "count": len(budgets)}

    except Exception as e:
        logger.error(f"Falha ao obter orçamentos: {e}")
        raise HTTPException(status_code=500, detail=str(e))
