"""Endpoints de API para anomalias de custo."""
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from datetime import datetime, timedelta
from typing import Optional
import logging
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)
router = APIRouter()


class AnomalyResponse(BaseModel):
    date: datetime
    service: str
    cloud: str
    actual_cost: float
    expected_cost: float
    deviation_pct: float
    severity: str
    z_score: float
    description: str


@router.get("/", response_model=list[AnomalyResponse])
async def get_anomalies(
    days: int = Query(default=30, ge=7, le=365),
    cloud: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None, description="LOW | MEDIUM | HIGH | CRITICAL"),
    limit: int = Query(default=50, ge=1, le=200),
):
    """Retorna as anomalias de custo detectadas no período especificado."""
    try:
        from src.analyzers.cost_anomaly_detector import detect_all_anomalies

        end = datetime.utcnow()
        start = end - timedelta(days=days)

        cost_df = _collect_cost_data(start, end, cloud)

        if cost_df.empty:
            return []

        anomalies = detect_all_anomalies(cost_df)

        if severity:
            anomalies = [a for a in anomalies if a.severity == severity.upper()]

        return [
            AnomalyResponse(
                date=a.date,
                service=a.service,
                cloud=a.cloud,
                actual_cost=a.actual_cost,
                expected_cost=a.expected_cost,
                deviation_pct=a.deviation_pct,
                severity=a.severity,
                z_score=a.z_score,
                description=a.description,
            )
            for a in anomalies[:limit]
        ]

    except Exception as e:
        logger.error(f"Detecção de anomalias falhou: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/summary")
async def get_anomaly_summary(
    days: int = Query(default=30, ge=7, le=365),
):
    """Retorna a contagem de anomalias por severidade."""
    try:
        from src.analyzers.cost_anomaly_detector import detect_all_anomalies

        end = datetime.utcnow()
        start = end - timedelta(days=days)
        cost_df = _collect_cost_data(start, end, None)

        if cost_df.empty:
            return {"total": 0, "by_severity": {}}

        anomalies = detect_all_anomalies(cost_df)

        by_severity: dict[str, int] = {}
        for a in anomalies:
            by_severity[a.severity] = by_severity.get(a.severity, 0) + 1

        total_extra = sum(max(0.0, a.actual_cost - a.expected_cost) for a in anomalies)

        return {
            "total": len(anomalies),
            "by_severity": by_severity,
            "total_excess_spend": round(total_extra, 2),
            "period_days": days,
            "generated_at": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        logger.error(f"Resumo de anomalias falhou: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _collect_cost_data(start: datetime, end: datetime, cloud_filter: Optional[str]) -> pd.DataFrame:
    """Coleta dados de custo de todas as nuvens configuradas."""
    dfs = []

    if not cloud_filter or cloud_filter == "AWS":
        try:
            from src.collectors.aws_cost_collector import AWSCostCollector
            df = AWSCostCollector().get_daily_costs(start_date=start, end_date=end)
            if not df.empty:
                dfs.append(df)
        except Exception as e:
            logger.warning(f"Coleta AWS ignorada: {e}")

    if not cloud_filter or cloud_filter == "Azure":
        try:
            from src.collectors.azure_cost_collector import AzureCostCollector
            df = AzureCostCollector().get_daily_costs(start_date=start, end_date=end)
            if not df.empty:
                dfs.append(df)
        except Exception as e:
            logger.warning(f"Coleta Azure ignorada: {e}")

    if not dfs:
        return pd.DataFrame()

    combined = pd.concat(dfs, ignore_index=True)
    combined["UsageDate"] = pd.to_datetime(combined["UsageDate"])
    return combined
