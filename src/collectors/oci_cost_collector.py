"""Coletor de custos da Oracle Cloud Infrastructure usando o SDK Python da OCI."""
import pandas as pd
from datetime import datetime, timedelta
from typing import Optional
import logging
import os

logger = logging.getLogger(__name__)


class OCICostCollector:
    """Coleta dados de uso e custo da Oracle Cloud Infrastructure."""

    def __init__(
        self,
        tenancy_id: str = None,
        config_file: str = "~/.oci/config",
        profile: str = "DEFAULT",
    ):
        self.tenancy_id = tenancy_id or os.environ.get("OCI_TENANCY_OCID", "")
        self._init_clients(config_file, profile)

    def _init_clients(self, config_file: str, profile: str) -> None:
        try:
            import oci
            config = oci.config.from_file(config_file, profile)
            self.usage_client = oci.usageapi.UsageapiClient(config)
            self.identity_client = oci.identity.IdentityClient(config)
            self._oci = oci
            logger.info("Clientes OCI inicializados com sucesso")
        except ImportError:
            logger.warning("OCI SDK não instalado — instale com: pip install oci")
            self.usage_client = None
            self.identity_client = None
            self._oci = None
        except Exception as e:
            logger.error(f"OCI config initialization failed: {e}")
            self.usage_client = None

    def get_daily_costs(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        compartment_depth: int = 6,
        granularity: str = "DAILY",
    ) -> pd.DataFrame:
        """Busca dados de custo e uso da OCI com agrupamento por compartimento."""
        if self.usage_client is None:
            logger.warning("Cliente OCI não disponível — retornando DataFrame vazio")
            return pd.DataFrame()

        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=30)
        if not end_date:
            end_date = datetime.utcnow()

        try:
            request_summaries = self._oci.usageapi.models.RequestSummarizedUsagesDetails(
                tenant_id=self.tenancy_id,
                time_usage_started=start_date,
                time_usage_ended=end_date,
                granularity=granularity,
                query_type="COST",
                group_by=["service", "compartmentName", "region", "skuName"],
                compartment_depth=compartment_depth,
                filter=None,
            )

            all_rows = []
            response = self.usage_client.request_summarized_usages(request_summaries)

            while True:
                for item in response.data.items:
                    all_rows.append({
                        "UsageDate": item.time_usage_started,
                        "Cost": float(item.computed_amount or 0),
                        "Currency": item.currency,
                        "Cloud": "OCI",
                        "SERVICE": item.service,
                        "CompartmentName": item.compartment_name or "root",
                        "Region": item.region,
                        "SKU": item.sku_name,
                        "Quantity": float(item.computed_quantity or 0),
                        "Unit": item.unit,
                    })

                if not response.data.next_page:
                    break
                response = self.usage_client.request_summarized_usages(
                    request_summaries, page=response.data.next_page
                )

            df = pd.DataFrame(all_rows)
            if not df.empty:
                df["UsageDate"] = pd.to_datetime(df["UsageDate"])
                df["CollectedAt"] = datetime.utcnow()

            logger.info(f"OCI: collected {len(df)} records | Total: ${df['Cost'].sum():.2f}")
            return df

        except Exception as e:
            logger.error(f"OCI cost collection failed: {e}")
            return pd.DataFrame()

    def get_costs_by_compartment(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
    ) -> pd.DataFrame:
        """Agrega custos OCI por compartimento para estorno (chargeback)."""
        df = self.get_daily_costs(start_date=start_date, end_date=end_date)
        if df.empty:
            return df

        return (
            df.groupby(["CompartmentName", "Region", "SERVICE"])["Cost"]
            .sum()
            .reset_index()
            .sort_values("Cost", ascending=False)
        )

    def get_top_services(self, n: int = 10, days: int = 30) -> pd.DataFrame:
        """Retorna os N principais serviços OCI por gasto nos últimos N dias."""
        df = self.get_daily_costs(
            start_date=datetime.utcnow() - timedelta(days=days),
            end_date=datetime.utcnow(),
        )
        if df.empty:
            return df

        return (
            df.groupby("SERVICE")["Cost"]
            .sum()
            .nlargest(n)
            .reset_index()
            .rename(columns={"Cost": "TotalCost"})
        )

    def list_compartments(self) -> list[dict]:
        """Lista todos os compartimentos OCI do tenancy."""
        if self.identity_client is None:
            return []
        try:
            compartments = []
            response = self.identity_client.list_compartments(
                self.tenancy_id,
                compartment_id_in_subtree=True,
                lifecycle_state="ACTIVE",
            )
            for c in response.data:
                compartments.append({
                    "id": c.id,
                    "name": c.name,
                    "description": c.description,
                    "state": c.lifecycle_state,
                })
            return compartments
        except Exception as e:
            logger.error(f"Failed to list OCI compartments: {e}")
            return []


def main():
    collector = OCICostCollector()

    df = collector.get_daily_costs(
        start_date=datetime.utcnow() - timedelta(days=30),
        end_date=datetime.utcnow(),
    )

    if df.empty:
        print("No OCI cost data collected (check OCI SDK installation and config)")
        return

    print(f"\nOCI Cost Summary (last 30d):")
    print(f"  Total spend: ${df['Cost'].sum():,.2f}")
    print(f"\n  Top services:")
    print(df.groupby("SERVICE")["Cost"].sum().nlargest(5).to_string())
    print(f"\n  By compartment:")
    print(df.groupby("CompartmentName")["Cost"].sum().nlargest(5).to_string())


if __name__ == "__main__":
    main()
