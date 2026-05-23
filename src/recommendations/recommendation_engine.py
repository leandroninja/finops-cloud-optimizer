"""Motor de recomendações: agrega desperdícios, anomalias e rightsizing em ações priorizadas."""
import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
import logging

from src.analyzers.waste_detector import WasteItem, get_all_cloud_waste
from src.analyzers.cost_anomaly_detector import CostAnomaly

logger = logging.getLogger(__name__)


@dataclass
class Recommendation:
    """Uma recomendação de otimização de custo priorizada."""
    id: str
    category: str          # WASTE | RIGHTSIZING | RESERVED_INSTANCE | SAVINGS_PLAN | ANOMALY | ARCHITECTURE
    cloud: str
    title: str
    description: str
    estimated_monthly_savings: float
    estimated_annual_savings: float
    effort: str            # BAIXO | MÉDIO | ALTO
    risk: str              # BAIXO | MÉDIO | ALTO
    priority_score: float  # 0-100
    resource_id: Optional[str]
    resource_name: Optional[str]
    action_steps: list[str] = field(default_factory=list)
    tags: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.utcnow)


class RecommendationEngine:
    """Agrega os achados de todos os analisadores em recomendações priorizadas."""

    # Pesos de esforço e risco para o cálculo de prioridade
    EFFORT_WEIGHTS = {"LOW": 1.0, "MEDIUM": 0.7, "HIGH": 0.4}
    RISK_WEIGHTS   = {"LOW": 1.0, "MEDIUM": 0.8, "HIGH": 0.5}

    def __init__(self, min_monthly_savings: float = 10.0):
        self.min_monthly_savings = min_monthly_savings
        self._recommendations: list[Recommendation] = []

    def from_waste_items(self, waste_items: list[WasteItem]) -> list[Recommendation]:
        """Converte desperdícios detectados em recomendações."""
        recs = []
        for item in waste_items:
            if item.estimated_monthly_cost < self.min_monthly_savings:
                continue

            effort = "LOW"
            risk = "LOW"
            steps = [item.recommendation]

            if item.resource_type in ("VirtualMachine", "EC2Instance"):
                effort = "MEDIUM"
                risk = "MEDIUM"
                steps = [
                    "Verify the VM is truly unused by checking monitoring dashboards",
                    "Notify the resource owner via the 'Owner' tag",
                    item.recommendation,
                    "Remove resource after 7-day confirmation window",
                ]
            elif item.resource_type in ("ManagedDisk", "EBSVolume"):
                steps = [
                    f"Create snapshot of {item.resource_name} as backup",
                    "Delete the unattached disk",
                    "Monitor for 30 days to ensure nothing depends on it",
                ]
            elif item.resource_type == "LoadBalancer":
                effort = "MEDIUM"
                steps = [
                    "Check CloudWatch metrics for any traffic in last 30 days",
                    "Verify no DNS records point to this load balancer",
                    "Deregister targets and delete load balancer",
                ]

            rec = Recommendation(
                id=f"waste-{item.resource_type.lower()}-{abs(hash(item.resource_id)) % 100000:05d}",
                category="WASTE",
                cloud=item.cloud,
                title=f"Remove idle {item.resource_type}: {item.resource_name}",
                description=item.waste_reason,
                estimated_monthly_savings=item.estimated_monthly_cost,
                estimated_annual_savings=item.estimated_monthly_cost * 12,
                effort=effort,
                risk=risk,
                priority_score=0,
                resource_id=item.resource_id,
                resource_name=item.resource_name,
                action_steps=steps,
                tags=item.tags,
            )
            rec.priority_score = self._compute_priority(rec)
            recs.append(rec)

        return recs

    def from_anomalies(self, anomalies: list[CostAnomaly]) -> list[Recommendation]:
        """Gera recomendações de investigação para anomalias de custo."""
        recs = []
        seen_services = set()

        for anomaly in anomalies:
            key = f"{anomaly.cloud}:{anomaly.service}"
            if key in seen_services:
                continue
            seen_services.add(key)

            if anomaly.severity not in ("HIGH", "CRITICAL"):
                continue

            extra_cost = anomaly.actual_cost - anomaly.expected_cost
            if extra_cost < self.min_monthly_savings:
                continue

            rec = Recommendation(
                id=f"anomaly-{anomaly.cloud.lower()}-{anomaly.service.replace(' ', '-').lower()[:30]}",
                category="ANOMALY",
                cloud=anomaly.cloud,
                title=f"Investigate cost spike: {anomaly.service}",
                description=anomaly.description,
                estimated_monthly_savings=max(0.0, extra_cost),
                estimated_annual_savings=max(0.0, extra_cost) * 12,
                effort="MEDIUM",
                risk="LOW",
                priority_score=0,
                resource_id=None,
                resource_name=anomaly.service,
                action_steps=[
                    f"Review {anomaly.cloud} console for {anomaly.service} usage spikes on {anomaly.date.date()}",
                    "Check for unauthorized resource creation or misconfigured auto-scaling",
                    "Enable budget alerts for this service if not already set",
                    "Tag resources for cost allocation to identify responsible team",
                ],
            )
            rec.priority_score = self._compute_priority(rec) * (1.5 if anomaly.severity == "CRITICAL" else 1.0)
            recs.append(rec)

        return recs

    def from_rightsizing(self, rightsizing_data: list[dict]) -> list[Recommendation]:
        """Gera recomendações de rightsizing a partir dos dados do AWS Cost Explorer."""
        recs = []
        for item in rightsizing_data:
            savings = item.get("estimated_savings_monthly", 0)
            if savings < self.min_monthly_savings:
                continue

            current_type = item.get("current_type", "unknown")
            recommended_type = item.get("recommended_type", "unknown")
            cpu_avg = item.get("cpu_utilization_avg", 0)
            mem_avg = item.get("memory_utilization_avg", 0)

            effort = "LOW" if cpu_avg < 10 else "MEDIUM"
            risk = "LOW" if cpu_avg < 5 else ("MEDIUM" if cpu_avg < 20 else "HIGH")

            rec = Recommendation(
                id=f"rightsize-{item.get('instance_id', 'unknown')[:20]}",
                category="RIGHTSIZING",
                cloud="AWS",
                title=f"Rightsize EC2 {item.get('instance_id', 'N/A')} from {current_type} to {recommended_type}",
                description=(
                    f"Instance running at avg {cpu_avg:.1f}% CPU / {mem_avg:.1f}% memory. "
                    f"Downsizing to {recommended_type} saves ${savings:.2f}/month."
                ),
                estimated_monthly_savings=savings,
                estimated_annual_savings=savings * 12,
                effort=effort,
                risk=risk,
                priority_score=0,
                resource_id=item.get("instance_id"),
                resource_name=item.get("instance_id"),
                action_steps=[
                    f"Validate workload performance metrics over 30 days (avg CPU: {cpu_avg:.1f}%)",
                    f"Schedule maintenance window for instance type change to {recommended_type}",
                    "Change instance type (stop → modify → start) or use AWS Compute Optimizer",
                    "Monitor for 1 week post-change to confirm no performance degradation",
                ],
            )
            rec.priority_score = self._compute_priority(rec)
            recs.append(rec)

        return recs

    def from_ri_opportunities(self, cost_df: pd.DataFrame, coverage_df: pd.DataFrame = None) -> list[Recommendation]:
        """Identifica oportunidades de compra de Instâncias Reservadas."""
        recs = []
        if cost_df.empty:
            return recs

        service_col = "SERVICE" if "SERVICE" in cost_df.columns else (
            "ServiceName" if "ServiceName" in cost_df.columns else None
        )
        if not service_col:
            return recs

        monthly_by_service = (
            cost_df.groupby(service_col)["Cost"]
            .sum()
            .reset_index()
        )
        monthly_by_service["MonthlyAvg"] = monthly_by_service["Cost"] / max(
            1, (cost_df["UsageDate"].max() - cost_df["UsageDate"].min()).days / 30
        )

        # Serviços onde RI tipicamente faz sentido
        ri_eligible = {
            "Amazon EC2": 0.40,
            "Amazon RDS": 0.40,
            "Amazon ElastiCache": 0.35,
            "Amazon Redshift": 0.40,
            "Amazon OpenSearch Service": 0.35,
            "Azure Virtual Machines": 0.35,
            "Azure SQL Database": 0.30,
        }

        for _, row in monthly_by_service.iterrows():
            service = row[service_col]
            monthly_spend = row["MonthlyAvg"]
            discount = ri_eligible.get(service, 0)

            if discount == 0 or monthly_spend < 500:
                continue

            covered_pct = 0.0
            if coverage_df is not None and not coverage_df.empty and "Service" in coverage_df.columns:
                match = coverage_df[coverage_df["Service"] == service]
                if not match.empty:
                    covered_pct = match["CoveragePercent"].mean()

            if covered_pct >= 70:
                continue

            potential_savings = monthly_spend * discount * (1 - covered_pct / 100)

            rec = Recommendation(
                id=f"ri-{service.replace(' ', '-').lower()[:30]}",
                category="RESERVED_INSTANCE",
                cloud="AWS" if "Amazon" in service else "Azure",
                title=f"Purchase Reserved Instances for {service}",
                description=(
                    f"Current on-demand spend: ${monthly_spend:,.2f}/month. "
                    f"RI coverage: {covered_pct:.0f}%. "
                    f"1-year RI at {discount*100:.0f}% discount saves ~${potential_savings:,.2f}/month."
                ),
                estimated_monthly_savings=potential_savings,
                estimated_annual_savings=potential_savings * 12,
                effort="LOW",
                risk="LOW",
                priority_score=0,
                resource_id=None,
                resource_name=service,
                action_steps=[
                    f"Review last 90 days of {service} usage to confirm stable baseline",
                    "Use AWS Cost Explorer RI recommendations or Azure Reservations advisor",
                    f"Purchase 1-year convertible RIs for {covered_pct:.0f}% → 70% coverage",
                    "Set calendar reminder to review utilization quarterly",
                ],
            )
            rec.priority_score = self._compute_priority(rec)
            recs.append(rec)

        return recs

    def generate_all(
        self,
        cost_df: pd.DataFrame = None,
        waste_items: list[WasteItem] = None,
        anomalies: list[CostAnomaly] = None,
        rightsizing_data: list[dict] = None,
        ri_coverage_df: pd.DataFrame = None,
    ) -> list[Recommendation]:
        """Executa todos os geradores de recomendação e retorna os resultados ordenados."""
        all_recs: list[Recommendation] = []

        if waste_items:
            all_recs.extend(self.from_waste_items(waste_items))

        if anomalies:
            all_recs.extend(self.from_anomalies(anomalies))

        if rightsizing_data:
            all_recs.extend(self.from_rightsizing(rightsizing_data))

        if cost_df is not None and not cost_df.empty:
            all_recs.extend(self.from_ri_opportunities(cost_df, ri_coverage_df))

        all_recs.sort(key=lambda r: r.priority_score, reverse=True)
        self._recommendations = all_recs

        total_savings = sum(r.estimated_monthly_savings for r in all_recs)
        logger.info(
            f"Generated {len(all_recs)} recommendations | "
            f"Potential savings: ${total_savings:,.2f}/month (${total_savings*12:,.2f}/year)"
        )
        return all_recs

    def to_dataframe(self) -> pd.DataFrame:
        """Converte a lista de recomendações em um DataFrame."""
        if not self._recommendations:
            return pd.DataFrame()
        rows = []
        for r in self._recommendations:
            rows.append({
                "id": r.id,
                "category": r.category,
                "cloud": r.cloud,
                "title": r.title,
                "description": r.description,
                "monthly_savings": r.estimated_monthly_savings,
                "annual_savings": r.estimated_annual_savings,
                "effort": r.effort,
                "risk": r.risk,
                "priority_score": round(r.priority_score, 1),
                "resource_id": r.resource_id,
                "resource_name": r.resource_name,
            })
        return pd.DataFrame(rows)

    def _compute_priority(self, rec: Recommendation) -> float:
        """Pontuação = peso_economia * peso_esforço * peso_risco, normalizada de 0 a 100."""
        savings_score = min(100, rec.estimated_monthly_savings / 10)
        effort_mult = self.EFFORT_WEIGHTS.get(rec.effort, 0.5)
        risk_mult = self.RISK_WEIGHTS.get(rec.risk, 0.5)
        return round(savings_score * effort_mult * risk_mult, 2)


def run_full_analysis(cost_df: pd.DataFrame = None) -> pd.DataFrame:
    """Ponta a ponta: coleta desperdícios → detecta anomalias → gera recomendações."""
    from src.analyzers.cost_anomaly_detector import detect_all_anomalies

    engine = RecommendationEngine(min_monthly_savings=5.0)

    waste_df = get_all_cloud_waste()
    waste_items = []
    if not waste_df.empty:
        from src.analyzers.waste_detector import WasteItem
        for _, row in waste_df.iterrows():
            waste_items.append(WasteItem(**{k: row[k] for k in row.index}))

    anomalies = []
    if cost_df is not None and not cost_df.empty:
        anomalies = detect_all_anomalies(cost_df)

    recs = engine.generate_all(
        cost_df=cost_df,
        waste_items=waste_items,
        anomalies=anomalies,
    )

    return engine.to_dataframe()


if __name__ == "__main__":
    import numpy as np

    dates = pd.date_range("2024-01-01", "2024-03-31", freq="D")
    np.random.seed(42)
    df = pd.DataFrame({
        "UsageDate": np.tile(dates, 3),
        "Cost": np.random.normal(500, 80, len(dates) * 3),
        "Cloud": ["AWS"] * len(dates) + ["Azure"] * len(dates) + ["AWS"] * len(dates),
        "SERVICE": (
            ["Amazon EC2"] * len(dates) +
            ["Azure Virtual Machines"] * len(dates) +
            ["Amazon RDS"] * len(dates)
        ),
    })

    engine = RecommendationEngine()
    recs = engine.generate_all(cost_df=df)
    rec_df = engine.to_dataframe()

    total = rec_df["monthly_savings"].sum()
    print(f"\nTotal potential monthly savings: ${total:,.2f}")
    print(f"Total recommendations: {len(recs)}\n")
    print(rec_df[["category", "cloud", "title", "monthly_savings", "effort", "priority_score"]]
          .head(10).to_string(index=False))
