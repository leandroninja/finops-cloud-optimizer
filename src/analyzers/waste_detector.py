"""Detecção de desperdício em nuvem: discos não anexados, recursos ociosos, VMs paradas."""
import boto3
from azure.identity import DefaultAzureCredential
from azure.mgmt.compute import ComputeManagementClient
from azure.mgmt.network import NetworkManagementClient
import pandas as pd
from datetime import datetime, timedelta
from dataclasses import dataclass
import logging
import os

logger = logging.getLogger(__name__)


@dataclass
class WasteItem:
    """Representa um item de desperdício detectado."""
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


class AzureWasteDetector:
    """Detecta recursos ociosos e desperdiçados no Azure."""

    def __init__(self, subscription_id: str = None):
        self.subscription_id = subscription_id or os.environ["AZURE_SUBSCRIPTION_ID"]
        self.credential = DefaultAzureCredential()
        self.compute = ComputeManagementClient(self.credential, self.subscription_id)
        self.network = NetworkManagementClient(self.credential, self.subscription_id)

    def find_unattached_disks(self) -> list[WasteItem]:
        """Encontra discos gerenciados não anexados a nenhuma VM."""
        waste = []
        for disk in self.compute.disks.list():
            if disk.disk_state == "Unattached":
                size_gb = disk.disk_size_gb or 0
                monthly_cost = self._estimate_disk_cost(size_gb, disk.sku.name if disk.sku else "Standard_LRS")
                waste.append(WasteItem(
                    cloud="Azure",
                    resource_type="ManagedDisk",
                    resource_id=disk.id,
                    resource_name=disk.name,
                    region=disk.location,
                    estimated_monthly_cost=monthly_cost,
                    waste_reason=f"Unattached {size_gb}GB managed disk",
                    days_idle=self._days_since(disk.time_created),
                    recommendation="Delete unattached disk or create snapshot and delete",
                    tags=disk.tags or {},
                ))
        logger.info(f"Azure: {len(waste)} unattached disks found")
        return waste

    def find_unassociated_public_ips(self) -> list[WasteItem]:
        """Encontra endereços IP públicos não associados a nenhum recurso."""
        waste = []
        for pip in self.network.public_ip_addresses.list_all():
            if not pip.ip_configuration and pip.sku and pip.sku.name == "Standard":
                waste.append(WasteItem(
                    cloud="Azure",
                    resource_type="PublicIPAddress",
                    resource_id=pip.id,
                    resource_name=pip.name,
                    region=pip.location,
                    estimated_monthly_cost=3.65,
                    waste_reason="Standard public IP not associated with any resource",
                    days_idle=self._days_since(pip.tags.get("CreatedAt") if pip.tags else None),
                    recommendation="Delete unassociated public IP or associate with a resource",
                    tags=pip.tags or {},
                ))
        logger.info(f"Azure: {len(waste)} unassociated public IPs")
        return waste

    def find_stopped_vms_with_premium_disks(self) -> list[WasteItem]:
        """Encontra VMs paradas/desalocadas que ainda pagam por armazenamento Premium."""
        waste = []
        for vm in self.compute.virtual_machines.list_all():
            instance_view = self.compute.virtual_machines.instance_view(
                vm.id.split("/")[4], vm.name
            )
            statuses = [s.code for s in (instance_view.statuses or [])]
            is_deallocated = any("deallocated" in s.lower() for s in statuses)

            if is_deallocated:
                has_premium = False
                premium_disks = []
                if vm.storage_profile:
                    os_disk = vm.storage_profile.os_disk
                    if os_disk and hasattr(os_disk, "managed_disk") and os_disk.managed_disk:
                        if "Premium" in (os_disk.managed_disk.storage_account_type or ""):
                            has_premium = True
                            premium_disks.append(os_disk.name)

                if has_premium:
                    waste.append(WasteItem(
                        cloud="Azure",
                        resource_type="VirtualMachine",
                        resource_id=vm.id,
                        resource_name=vm.name,
                        region=vm.location,
                        estimated_monthly_cost=50.0,
                        waste_reason=f"Deallocated VM still paying for Premium SSD: {premium_disks}",
                        days_idle=0,
                        recommendation="Convert Premium SSD to Standard SSD while VM is stopped, or delete if unused",
                        tags=vm.tags or {},
                    ))

        logger.info(f"Azure: {len(waste)} stopped VMs with Premium storage")
        return waste

    def get_all_waste(self) -> list[WasteItem]:
        """Executa todos os detectores de desperdício e retorna os resultados combinados."""
        all_waste = []
        all_waste.extend(self.find_unattached_disks())
        all_waste.extend(self.find_unassociated_public_ips())
        all_waste.extend(self.find_stopped_vms_with_premium_disks())

        total_waste = sum(w.estimated_monthly_cost for w in all_waste)
        logger.info(f"Azure total waste: ${total_waste:,.2f}/month across {len(all_waste)} resources")
        return all_waste

    def _estimate_disk_cost(self, size_gb: int, sku: str) -> float:
        price_per_gb = {"Premium_LRS": 0.17, "StandardSSD_LRS": 0.08, "Standard_LRS": 0.05}
        return size_gb * price_per_gb.get(sku, 0.08)

    def _days_since(self, dt) -> int:
        if not dt:
            return 0
        if isinstance(dt, str):
            try:
                dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
            except Exception:
                return 0
        if dt.tzinfo:
            from datetime import timezone
            return (datetime.now(timezone.utc) - dt).days
        return (datetime.utcnow() - dt).days


class AWSWasteDetector:
    """Detecta recursos ociosos e desperdiçados na AWS."""

    def __init__(self, region: str = "us-east-1"):
        self.ec2 = boto3.client("ec2", region_name=region)
        self.elb = boto3.client("elbv2", region_name=region)
        self.region = region

    def find_unattached_ebs_volumes(self) -> list[WasteItem]:
        """Encontra volumes EBS não anexados a nenhuma instância."""
        waste = []
        paginator = self.ec2.get_paginator("describe_volumes")

        for page in paginator.paginate(Filters=[{"Name": "status", "Values": ["available"]}]):
            for vol in page["Volumes"]:
                size_gb = vol["Size"]
                vol_type = vol["VolumeType"]
                monthly_cost = self._ebs_monthly_cost(size_gb, vol_type)
                tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
                days_idle = (datetime.utcnow() - vol["CreateTime"].replace(tzinfo=None)).days

                waste.append(WasteItem(
                    cloud="AWS",
                    resource_type="EBSVolume",
                    resource_id=vol["VolumeId"],
                    resource_name=tags.get("Name", vol["VolumeId"]),
                    region=self.region,
                    estimated_monthly_cost=monthly_cost,
                    waste_reason=f"Unattached {size_gb}GB {vol_type} EBS volume",
                    days_idle=days_idle,
                    recommendation="Create snapshot and delete volume, or delete directly if no data needed",
                    tags=tags,
                ))

        logger.info(f"AWS: {len(waste)} unattached EBS volumes (${sum(w.estimated_monthly_cost for w in waste):,.2f}/mo)")
        return waste

    def find_idle_load_balancers(self) -> list[WasteItem]:
        """Encontra Load Balancers de Aplicação/Rede sem tráfego."""
        import boto3
        cw = boto3.client("cloudwatch", region_name=self.region)
        waste = []

        paginator = self.elb.get_paginator("describe_load_balancers")
        for page in paginator.paginate():
            for lb in page["LoadBalancers"]:
                end = datetime.utcnow()
                start = end - timedelta(days=7)

                metrics = cw.get_metric_statistics(
                    Namespace="AWS/ApplicationELB",
                    MetricName="RequestCount",
                    Dimensions=[{"Name": "LoadBalancer", "Value": lb["LoadBalancerArn"].split(":")[-1]}],
                    StartTime=start,
                    EndTime=end,
                    Period=86400,
                    Statistics=["Sum"],
                )

                total_requests = sum(p["Sum"] for p in metrics.get("Datapoints", []))

                if total_requests == 0:
                    tags_resp = self.elb.describe_tags(ResourceArns=[lb["LoadBalancerArn"]])
                    tags = {t["Key"]: t["Value"] for tg in tags_resp["TagDescriptions"] for t in tg["Tags"]}
                    waste.append(WasteItem(
                        cloud="AWS",
                        resource_type="LoadBalancer",
                        resource_id=lb["LoadBalancerArn"],
                        resource_name=lb["LoadBalancerName"],
                        region=self.region,
                        estimated_monthly_cost=16.43,
                        waste_reason="ALB with 0 requests in last 7 days",
                        days_idle=7,
                        recommendation="Delete idle load balancer",
                        tags=tags,
                    ))

        logger.info(f"AWS: {len(waste)} idle load balancers")
        return waste

    def get_all_waste(self) -> list[WasteItem]:
        all_waste = []
        all_waste.extend(self.find_unattached_ebs_volumes())
        all_waste.extend(self.find_idle_load_balancers())
        total = sum(w.estimated_monthly_cost for w in all_waste)
        logger.info(f"AWS total waste: ${total:,.2f}/month")
        return all_waste

    def _ebs_monthly_cost(self, size_gb: int, vol_type: str) -> float:
        prices = {"gp3": 0.08, "gp2": 0.10, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.025}
        return size_gb * prices.get(vol_type, 0.08)


def get_all_cloud_waste() -> pd.DataFrame:
    """Coleta desperdícios de todas as nuvens configuradas."""
    all_waste = []

    try:
        azure = AzureWasteDetector()
        all_waste.extend(azure.get_all_waste())
    except Exception as e:
        logger.error(f"Azure waste detection failed: {e}")

    try:
        aws = AWSWasteDetector()
        all_waste.extend(aws.get_all_waste())
    except Exception as e:
        logger.error(f"AWS waste detection failed: {e}")

    if not all_waste:
        return pd.DataFrame()

    df = pd.DataFrame([w.__dict__ for w in all_waste])
    df = df.sort_values("estimated_monthly_cost", ascending=False)

    total = df["estimated_monthly_cost"].sum()
    logger.info(f"Total waste across all clouds: ${total:,.2f}/month")

    return df


if __name__ == "__main__":
    df = get_all_cloud_waste()
    if not df.empty:
        print(f"\nCloud Waste Report")
        print(f"Total monthly waste: ${df['estimated_monthly_cost'].sum():,.2f}")
        print(f"\nTop 10 waste items:")
        print(df[["cloud", "resource_type", "resource_name", "estimated_monthly_cost", "waste_reason"]]
              .head(10).to_string(index=False))
