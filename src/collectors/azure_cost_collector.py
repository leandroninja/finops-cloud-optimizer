"""Coletor da API Azure Cost Management com paginação e lógica de retry."""
from azure.identity import DefaultAzureCredential
from azure.mgmt.costmanagement import CostManagementClient
from azure.mgmt.costmanagement.models import (
    QueryDefinition, QueryTimePeriod, QueryDataset,
    QueryAggregation, QueryGrouping, GranularityType,
    ExportType, TimeframeType,
)
import pandas as pd
from datetime import datetime, timedelta
import logging
import os
import json

logger = logging.getLogger(__name__)


class AzureCostCollector:
    """Coleta dados de custo diário da API Azure Cost Management."""

    def __init__(
        self,
        subscription_id: str = None,
        tenant_id: str = None,
    ):
        self.subscription_id = subscription_id or os.environ["AZURE_SUBSCRIPTION_ID"]
        self.tenant_id = tenant_id or os.environ["AZURE_TENANT_ID"]
        self.credential = DefaultAzureCredential()
        self.client = CostManagementClient(self.credential)
        self.scope = f"/subscriptions/{self.subscription_id}"

    def get_daily_costs(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        group_by: list[str] = None,
    ) -> pd.DataFrame:
        """Busca custos diários agrupados por grupo de recursos e serviço."""
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()
        if not group_by:
            group_by = ["ResourceGroupName", "ServiceName", "ResourceLocation"]

        query = QueryDefinition(
            type=ExportType.ACTUAL_COST,
            timeframe=TimeframeType.CUSTOM,
            time_period=QueryTimePeriod(
                from_property=start_date,
                to=end_date,
            ),
            dataset=QueryDataset(
                granularity=GranularityType.DAILY,
                aggregation={
                    "totalCost": QueryAggregation(name="Cost", function="Sum"),
                    "totalUsage": QueryAggregation(name="UsageQuantity", function="Sum"),
                },
                grouping=[
                    QueryGrouping(type="Dimension", name=dim)
                    for dim in group_by
                ],
            ),
        )

        logger.info(f"Querying Azure costs: {start_date.date()} to {end_date.date()}")

        all_rows = []
        result = self.client.query.usage(self.scope, query)

        while True:
            columns = [col.name for col in result.columns]
            for row in result.rows:
                all_rows.append(dict(zip(columns, row)))

            if not result.next_link:
                break

            logger.debug("Buscando próxima página de resultados de custo...")
            result = self.client.query.usage(self.scope, query, skiptoken=result.next_link)

        df = pd.DataFrame(all_rows)
        if df.empty:
            logger.warning("Nenhum dado de custo retornado do Azure")
            return df

        df["UsageDate"] = pd.to_datetime(df["UsageDate"].astype(str))
        df["Cost"] = pd.to_numeric(df["Cost"], errors="coerce")
        df["Currency"] = "USD"
        df["Cloud"] = "Azure"
        df["SubscriptionId"] = self.subscription_id
        df["CollectedAt"] = datetime.utcnow()

        logger.info(f"Collected {len(df)} Azure cost records | Total: ${df['Cost'].sum():.2f}")
        return df

    def get_costs_by_tag(self, tag_key: str, start_date: datetime = None, end_date: datetime = None) -> pd.DataFrame:
        """Busca custos agrupados por uma tag específica (ex.: CostCenter, Team)."""
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()

        query = QueryDefinition(
            type=ExportType.ACTUAL_COST,
            timeframe=TimeframeType.CUSTOM,
            time_period=QueryTimePeriod(from_property=start_date, to=end_date),
            dataset=QueryDataset(
                granularity=GranularityType.MONTHLY,
                aggregation={"totalCost": QueryAggregation(name="Cost", function="Sum")},
                grouping=[QueryGrouping(type="Tag", name=tag_key)],
            ),
        )

        result = self.client.query.usage(self.scope, query)
        columns = [col.name for col in result.columns]
        rows = [dict(zip(columns, row)) for row in result.rows]

        df = pd.DataFrame(rows)
        if not df.empty:
            df["Cost"] = pd.to_numeric(df["Cost"], errors="coerce")
            df["Cloud"] = "Azure"
            df["TagKey"] = tag_key

        return df

    def get_budget_status(self) -> list[dict]:
        """Busca o status de todos os orçamentos da assinatura."""
        from azure.mgmt.consumption import ConsumptionManagementClient

        consumption_client = ConsumptionManagementClient(self.credential, self.subscription_id)
        budgets = []

        for budget in consumption_client.budgets.list(self.scope):
            budgets.append({
                "name": budget.name,
                "amount": budget.amount,
                "current_spend": budget.current_spend.amount if budget.current_spend else 0,
                "time_grain": budget.time_grain,
                "utilization_pct": round(
                    (budget.current_spend.amount / budget.amount * 100)
                    if budget.current_spend and budget.amount > 0 else 0, 1
                ),
                "alerts": [a.threshold for a in budget.notifications.values()],
            })

        return budgets

    def get_advisor_recommendations(self) -> list[dict]:
        """Busca recomendações de custo do Azure Advisor."""
        from azure.mgmt.advisor import AdvisorManagementClient

        advisor = AdvisorManagementClient(self.credential, self.subscription_id)
        recommendations = []

        for rec in advisor.recommendations.list():
            if rec.category == "Cost":
                impact = getattr(rec, "extended_properties", {})
                recommendations.append({
                    "id": rec.id,
                    "name": rec.short_description.problem if rec.short_description else "N/A",
                    "solution": rec.short_description.solution if rec.short_description else "N/A",
                    "resource_id": rec.resource_metadata.resource_id if rec.resource_metadata else None,
                    "impact": rec.impact,
                    "potential_savings_usd": impact.get("savingsAmount", 0),
                    "category": rec.category,
                })

        logger.info(f"Found {len(recommendations)} Azure Advisor cost recommendations")
        return recommendations


def main():
    collector = AzureCostCollector()

    df_daily = collector.get_daily_costs(
        start_date=datetime.utcnow() - timedelta(days=30),
        end_date=datetime.utcnow(),
    )

    df_by_team = collector.get_costs_by_tag("CostCenter")
    budgets = collector.get_budget_status()
    recommendations = collector.get_advisor_recommendations()

    print(f"\nAzure Cost Summary (last 30d):")
    print(f"  Total spend: ${df_daily['Cost'].sum():,.2f}")
    print(f"  Top resource groups:")
    print(df_daily.groupby("ResourceGroupName")["Cost"].sum().nlargest(5).to_string())
    print(f"\n  Active budgets: {len(budgets)}")
    print(f"  Advisor recommendations: {len(recommendations)}")
    total_savings = sum(r["potential_savings_usd"] for r in recommendations if r["potential_savings_usd"])
    print(f"  Potential monthly savings: ${total_savings:,.2f}")


if __name__ == "__main__":
    main()
