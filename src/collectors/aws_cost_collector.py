"""Coletor do AWS Cost Explorer com análise de Savings Plans e cobertura de RI."""
import boto3
import pandas as pd
from datetime import datetime, timedelta
from typing import Optional
import logging
import os

logger = logging.getLogger(__name__)


class AWSCostCollector:
    """Coleta dados de custo e uso da API AWS Cost Explorer."""

    def __init__(self, region: str = "us-east-1"):
        self.ce_client = boto3.client("ce", region_name=region)
        self.budgets_client = boto3.client("budgets", region_name=region)
        self.account_id = boto3.client("sts", region_name=region) \
                               .get_caller_identity()["Account"]

    def get_daily_costs(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        group_by: list[dict] = None,
        filter_dict: dict = None,
    ) -> pd.DataFrame:
        """Busca custos diários do Cost Explorer com agrupamento flexível."""
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()
        if not group_by:
            group_by = [
                {"Type": "DIMENSION", "Key": "SERVICE"},
                {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"},
            ]

        params = {
            "TimePeriod": {
                "Start": start_date.strftime("%Y-%m-%d"),
                "End": end_date.strftime("%Y-%m-%d"),
            },
            "Granularity": "DAILY",
            "Metrics": ["BlendedCost", "UsageQuantity", "UnblendedCost"],
            "GroupBy": group_by,
        }

        if filter_dict:
            params["Filter"] = filter_dict

        all_results = []
        token = None

        while True:
            if token:
                params["NextPageToken"] = token

            response = self.ce_client.get_cost_and_usage(**params)

            for result in response["ResultsByTime"]:
                date = result["TimePeriod"]["Start"]
                for group in result.get("Groups", []):
                    keys = group["Keys"]
                    metrics = group["Metrics"]
                    row = {
                        "UsageDate": date,
                        "Cost": float(metrics["BlendedCost"]["Amount"]),
                        "UnblendedCost": float(metrics["UnblendedCost"]["Amount"]),
                        "Currency": metrics["BlendedCost"]["Unit"],
                    }
                    for i, g in enumerate(group_by):
                        row[g["Key"]] = keys[i] if i < len(keys) else ""
                    all_results.append(row)

            token = response.get("NextPageToken")
            if not token:
                break

        df = pd.DataFrame(all_results)
        if not df.empty:
            df["UsageDate"] = pd.to_datetime(df["UsageDate"])
            df["Cloud"] = "AWS"
            df["AccountId"] = self.account_id
            df["CollectedAt"] = datetime.utcnow()

        logger.info(f"AWS: collected {len(df)} records | Total: ${df['Cost'].sum():.2f}")
        return df

    def get_savings_plans_coverage(self, start_date: datetime = None, end_date: datetime = None) -> dict:
        """Analisa a utilização e cobertura dos Savings Plans."""
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()

        utilization = self.ce_client.get_savings_plans_utilization(
            TimePeriod={
                "Start": start_date.strftime("%Y-%m-%d"),
                "End": end_date.strftime("%Y-%m-%d"),
            },
            Granularity="MONTHLY",
        )

        coverage = self.ce_client.get_savings_plans_coverage(
            TimePeriod={
                "Start": start_date.strftime("%Y-%m-%d"),
                "End": end_date.strftime("%Y-%m-%d"),
            },
            Granularity="MONTHLY",
        )

        return {
            "utilization": utilization["Total"],
            "coverage": coverage["SavingsPlansCoverages"],
        }

    def get_ri_coverage(self, start_date: datetime = None, end_date: datetime = None) -> pd.DataFrame:
        """Obtém a cobertura e utilização de Instâncias Reservadas."""
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()

        response = self.ce_client.get_reservation_coverage(
            TimePeriod={
                "Start": start_date.strftime("%Y-%m-%d"),
                "End": end_date.strftime("%Y-%m-%d"),
            },
            Granularity="MONTHLY",
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )

        rows = []
        for period in response["CoveragesByTime"]:
            for group in period.get("Groups", []):
                coverage_pct = float(group["Coverage"]["CoverageHours"].get("CoverageHoursPercentage", 0))
                rows.append({
                    "Service": group["Attributes"].get("SERVICE", ""),
                    "CoveragePercent": coverage_pct,
                    "OnDemandHours": float(group["Coverage"]["CoverageHours"].get("OnDemandHours", 0)),
                    "ReservedHours": float(group["Coverage"]["CoverageHours"].get("ReservedHours", 0)),
                    "Period": period["TimePeriod"]["Start"],
                })

        return pd.DataFrame(rows)

    def get_cost_anomalies(self, days_back: int = 7) -> list[dict]:
        """Busca anomalias de custo detectadas pelo AWS Cost Anomaly Detection."""
        end = datetime.utcnow()
        start = end - timedelta(days=days_back)

        response = self.ce_client.get_anomalies(
            DateInterval={
                "StartDate": start.strftime("%Y-%m-%d"),
                "EndDate": end.strftime("%Y-%m-%d"),
            },
            MaxResults=50,
        )

        anomalies = []
        for a in response.get("Anomalies", []):
            anomalies.append({
                "id": a["AnomalyId"],
                "start_date": a["AnomalyStartDate"],
                "end_date": a.get("AnomalyEndDate"),
                "monitor_arn": a["MonitorArn"],
                "total_impact_usd": float(a["Impact"].get("TotalImpact", 0)),
                "expected_spend": float(a["Impact"].get("TotalExpectedSpend", 0)),
                "actual_spend": float(a["Impact"].get("TotalActualSpend", 0)),
                "root_cause": a.get("RootCauses", []),
            })

        logger.info(f"AWS: {len(anomalies)} anomalies detected in last {days_back}d")
        return anomalies

    def get_rightsizing_recommendations(self) -> list[dict]:
        """Busca recomendações de rightsizing para EC2 do Cost Explorer."""
        response = self.ce_client.get_rightsizing_recommendation(
            Service="AmazonEC2",
            Configuration={
                "RecommendationTarget": "CROSS_INSTANCE_FAMILY",
                "BenefitsConsidered": True,
            },
        )

        recommendations = []
        for rec in response.get("RightsizingRecommendations", []):
            if rec["RightsizingType"] == "Modify":
                details = rec.get("ModifyRecommendationDetail", {})
                target = details.get("TargetInstances", [{}])[0]
                recommendations.append({
                    "instance_id": rec["CurrentInstance"]["ResourceId"],
                    "current_type": rec["CurrentInstance"]["ResourceDetails"]["EC2ResourceDetails"]["InstanceType"],
                    "recommended_type": target.get("ResourceDetails", {}).get("EC2ResourceDetails", {}).get("InstanceType"),
                    "estimated_savings_monthly": float(target.get("EstimatedMonthlySavings", {}).get("Value", 0)),
                    "cpu_utilization_avg": float(rec["CurrentInstance"]["ResourceUtilization"]["EC2ResourceUtilization"].get("MaxCpuUtilizationPercentage", 0)),
                    "memory_utilization_avg": float(rec["CurrentInstance"]["ResourceUtilization"]["EC2ResourceUtilization"].get("MaxMemoryUtilizationPercentage", 0)),
                })

        logger.info(f"AWS: {len(recommendations)} rightsizing recommendations")
        return recommendations


def main():
    collector = AWSCostCollector()

    df = collector.get_daily_costs()
    anomalies = collector.get_cost_anomalies()
    rightsizing = collector.get_rightsizing_recommendations()
    ri_coverage = collector.get_ri_coverage()

    print("\nAWS Cost Summary (last 30d):")
    print(f"  Total spend: ${df['Cost'].sum():,.2f}")
    print(f"  Top services:")
    if not df.empty:
        print(df.groupby("SERVICE")["Cost"].sum().nlargest(5).to_string())
    print(f"\n  Anomalies detected: {len(anomalies)}")
    print(f"  Rightsizing recommendations: {len(rightsizing)}")
    savings = sum(r["estimated_savings_monthly"] for r in rightsizing)
    print(f"  Potential monthly savings (rightsizing): ${savings:,.2f}")

    if not ri_coverage.empty:
        avg_coverage = ri_coverage["CoveragePercent"].mean()
        print(f"  RI Coverage (avg): {avg_coverage:.1f}%")


if __name__ == "__main__":
    main()
