"""Testes unitários para a lógica de detecção de desperdício."""
import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from datetime import datetime, timezone, timedelta

from src.analyzers.waste_detector import (
    AzureWasteDetector,
    AWSWasteDetector,
    WasteItem,
)


# ── Auxiliares ────────────────────────────────────────────────────────────────

def _make_disk(name, state, size_gb, sku_name="Standard_LRS", location="eastus", tags=None, days_old=30):
    disk = MagicMock()
    disk.name = name
    disk.id = f"/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Compute/disks/{name}"
    disk.disk_state = state
    disk.disk_size_gb = size_gb
    disk.location = location
    disk.tags = tags or {}
    disk.sku = MagicMock()
    disk.sku.name = sku_name
    disk.time_created = datetime.now(timezone.utc) - timedelta(days=days_old)
    return disk


def _make_pip(name, ip_config=None, sku_name="Standard", location="eastus", tags=None):
    pip = MagicMock()
    pip.name = name
    pip.id = f"/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Network/publicIPAddresses/{name}"
    pip.ip_configuration = ip_config
    pip.location = location
    pip.tags = tags or {}
    pip.sku = MagicMock()
    pip.sku.name = sku_name
    return pip


def _make_ebs_volume(vol_id, size_gb=100, vol_type="gp3", tags=None):
    return {
        "VolumeId": vol_id,
        "Size": size_gb,
        "VolumeType": vol_type,
        "CreateTime": datetime.utcnow() - timedelta(days=14),
        "Tags": [{"Key": k, "Value": v} for k, v in (tags or {}).items()],
    }


# ── Testes de AzureWasteDetector ──────────────────────────────────────────────

class TestAzureWasteDetector:

    @pytest.fixture
    def detector(self):
        with patch("src.analyzers.waste_detector.DefaultAzureCredential"), \
             patch("src.analyzers.waste_detector.ComputeManagementClient") as mock_compute, \
             patch("src.analyzers.waste_detector.NetworkManagementClient") as mock_network:
            d = AzureWasteDetector(subscription_id="test-sub-id")
            d.compute = mock_compute.return_value
            d.network = mock_network.return_value
            return d

    def test_find_unattached_disks_returns_waste_items(self, detector):
        disks = [
            _make_disk("disk-orphan-1", "Unattached", 512, "Premium_LRS"),
            _make_disk("disk-attached", "Attached", 128),
            _make_disk("disk-orphan-2", "Unattached", 256, "StandardSSD_LRS"),
        ]
        detector.compute.disks.list.return_value = iter(disks)

        waste = detector.find_unattached_disks()

        assert len(waste) == 2
        names = {w.resource_name for w in waste}
        assert "disk-orphan-1" in names
        assert "disk-orphan-2" in names
        assert "disk-attached" not in names

    def test_disk_cost_calculation_premium(self, detector):
        disks = [_make_disk("disk-p", "Unattached", 1000, "Premium_LRS")]
        detector.compute.disks.list.return_value = iter(disks)

        waste = detector.find_unattached_disks()

        assert len(waste) == 1
        # Premium_LRS = $0,17/GB → 1000 GB = $170
        assert waste[0].estimated_monthly_cost == pytest.approx(170.0, abs=0.01)

    def test_disk_cost_calculation_standard(self, detector):
        disks = [_make_disk("disk-s", "Unattached", 500, "Standard_LRS")]
        detector.compute.disks.list.return_value = iter(disks)

        waste = detector.find_unattached_disks()
        # Standard_LRS = $0,05/GB → 500 GB = $25
        assert waste[0].estimated_monthly_cost == pytest.approx(25.0, abs=0.01)

    def test_disk_days_idle_calculated(self, detector):
        disks = [_make_disk("disk-old", "Unattached", 100, days_old=45)]
        detector.compute.disks.list.return_value = iter(disks)

        waste = detector.find_unattached_disks()
        assert waste[0].days_idle == pytest.approx(45, abs=2)

    def test_empty_disk_list(self, detector):
        detector.compute.disks.list.return_value = iter([])
        waste = detector.find_unattached_disks()
        assert waste == []

    def test_find_unassociated_standard_pips(self, detector):
        pips = [
            _make_pip("pip-orphan", ip_config=None, sku_name="Standard"),
            _make_pip("pip-attached", ip_config=MagicMock(), sku_name="Standard"),
            _make_pip("pip-basic", ip_config=None, sku_name="Basic"),
        ]
        detector.network.public_ip_addresses.list_all.return_value = iter(pips)

        waste = detector.find_unassociated_public_ips()

        assert len(waste) == 1
        assert waste[0].resource_name == "pip-orphan"
        assert waste[0].estimated_monthly_cost == pytest.approx(3.65, abs=0.01)

    def test_pip_basic_sku_not_flagged(self, detector):
        pips = [_make_pip("pip-basic", ip_config=None, sku_name="Basic")]
        detector.network.public_ip_addresses.list_all.return_value = iter(pips)

        waste = detector.find_unassociated_public_ips()
        assert waste == []

    def test_waste_item_has_all_fields(self, detector):
        disks = [_make_disk("disk-check", "Unattached", 200, "StandardSSD_LRS")]
        detector.compute.disks.list.return_value = iter(disks)

        waste = detector.find_unattached_disks()
        item = waste[0]

        assert item.cloud == "Azure"
        assert item.resource_type == "ManagedDisk"
        assert item.region == "eastus"
        assert isinstance(item.tags, dict)
        assert item.recommendation != ""

    def test_get_all_waste_calls_all_detectors(self, detector):
        detector.compute.disks.list.return_value = iter([])
        detector.network.public_ip_addresses.list_all.return_value = iter([])
        detector.compute.virtual_machines.list_all.return_value = iter([])

        all_waste = detector.get_all_waste()
        assert isinstance(all_waste, list)

    def test_disk_null_size_handled(self, detector):
        disk = _make_disk("disk-null", "Unattached", None)
        disk.disk_size_gb = None
        detector.compute.disks.list.return_value = iter([disk])

        waste = detector.find_unattached_disks()
        assert len(waste) == 1
        assert waste[0].estimated_monthly_cost == 0.0


# ── Testes de AWSWasteDetector ────────────────────────────────────────────────

class TestAWSWasteDetector:

    @pytest.fixture
    def detector(self):
        with patch("src.analyzers.waste_detector.boto3") as mock_boto3:
            mock_boto3.client.return_value = MagicMock()
            d = AWSWasteDetector(region="us-east-1")
            d.ec2 = MagicMock()
            d.elb = MagicMock()
            return d

    def _mock_paginator(self, mock_client, method, pages):
        paginator = MagicMock()
        paginator.paginate.return_value = iter(pages)
        mock_client.get_paginator.return_value = paginator

    def test_find_unattached_ebs_volumes(self, detector):
        vols = [
            _make_ebs_volume("vol-aaa", size_gb=100, vol_type="gp3"),
            _make_ebs_volume("vol-bbb", size_gb=500, vol_type="io1"),
        ]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()

        assert len(waste) == 2
        ids = {w.resource_id for w in waste}
        assert "vol-aaa" in ids
        assert "vol-bbb" in ids

    def test_ebs_cost_calculation_gp3(self, detector):
        vols = [_make_ebs_volume("vol-gp3", size_gb=100, vol_type="gp3")]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        # gp3 = $0,08/GB → 100 GB = $8
        assert waste[0].estimated_monthly_cost == pytest.approx(8.0, abs=0.01)

    def test_ebs_cost_calculation_io1(self, detector):
        vols = [_make_ebs_volume("vol-io1", size_gb=200, vol_type="io1")]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        # io1 = $0,125/GB → 200 GB = $25
        assert waste[0].estimated_monthly_cost == pytest.approx(25.0, abs=0.01)

    def test_ebs_volume_tags_extracted(self, detector):
        vols = [_make_ebs_volume("vol-tagged", tags={"Name": "my-volume", "Team": "devops"})]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        assert waste[0].resource_name == "my-volume"
        assert waste[0].tags["Team"] == "devops"

    def test_ebs_volume_no_tags_uses_id(self, detector):
        vols = [_make_ebs_volume("vol-no-tags")]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        assert waste[0].resource_name == "vol-no-tags"

    def test_ebs_empty_returns_empty(self, detector):
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": []}])
        waste = detector.find_unattached_ebs_volumes()
        assert waste == []

    def test_find_idle_load_balancers(self, detector):
        with patch("src.analyzers.waste_detector.boto3") as mock_boto3:
            cw_client = MagicMock()
            mock_boto3.client.return_value = cw_client
            cw_client.get_metric_statistics.return_value = {"Datapoints": []}

            lbs = [{"LoadBalancerArn": "arn:aws:elasticloadbalancing:us-east-1:123:loadbalancer/app/test-lb/abc",
                    "LoadBalancerName": "test-lb"}]
            self._mock_paginator(detector.elb, "describe_load_balancers", [{"LoadBalancers": lbs}])

            tags_resp = {"TagDescriptions": [{"Tags": [{"Key": "Env", "Value": "dev"}]}]}
            detector.elb.describe_tags.return_value = tags_resp

            waste = detector.find_idle_load_balancers()
            assert len(waste) == 1
            assert waste[0].resource_name == "test-lb"
            assert waste[0].estimated_monthly_cost == pytest.approx(16.43, abs=0.01)

    def test_waste_item_cloud_is_aws(self, detector):
        vols = [_make_ebs_volume("vol-cloud")]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        assert all(w.cloud == "AWS" for w in waste)

    def test_unknown_vol_type_uses_default_price(self, detector):
        vols = [_make_ebs_volume("vol-exotic", size_gb=100, vol_type="mystery-type")]
        self._mock_paginator(detector.ec2, "describe_volumes", [{"Volumes": vols}])

        waste = detector.find_unattached_ebs_volumes()
        # fallback padrão = $0,08/GB
        assert waste[0].estimated_monthly_cost == pytest.approx(8.0, abs=0.01)


# ── Dataclass WasteItem ────────────────────────────────────────────────────────

class TestWasteItem:

    def test_waste_item_instantiation(self):
        item = WasteItem(
            cloud="AWS",
            resource_type="EBSVolume",
            resource_id="vol-123",
            resource_name="my-volume",
            region="us-east-1",
            estimated_monthly_cost=8.0,
            waste_reason="Unattached 100GB gp3 EBS volume",
            days_idle=14,
            recommendation="Create snapshot and delete",
            tags={"Team": "devops"},
        )
        assert item.cloud == "AWS"
        assert item.estimated_monthly_cost == 8.0

    def test_waste_item_to_dict(self):
        item = WasteItem(
            cloud="Azure", resource_type="ManagedDisk", resource_id="id",
            resource_name="disk", region="eastus", estimated_monthly_cost=17.0,
            waste_reason="reason", days_idle=7, recommendation="rec", tags={},
        )
        d = item.__dict__
        assert "cloud" in d
        assert "estimated_monthly_cost" in d
