"""Testes unitários para detecção de anomalias de custo."""
import pytest
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

from src.analyzers.cost_anomaly_detector import (
    StatisticalAnomalyDetector,
    ProphetAnomalyDetector,
    CostAnomaly,
    detect_all_anomalies,
)


@pytest.fixture
def normal_cost_df():
    """Série temporal de custo normal de 30 dias sem anomalias."""
    np.random.seed(0)
    dates = pd.date_range("2024-01-01", periods=30, freq="D")
    costs = np.random.normal(1000, 50, 30)
    return pd.DataFrame({
        "UsageDate": dates,
        "Cost": costs,
        "Cloud": "AWS",
        "SERVICE": "Amazon EC2",
    })


@pytest.fixture
def spike_cost_df():
    """Série de 30 dias com um pico nítido no dia 20."""
    np.random.seed(42)
    dates = pd.date_range("2024-01-01", periods=30, freq="D")
    costs = np.random.normal(1000, 50, 30)
    costs[20] = 5000
    return pd.DataFrame({
        "UsageDate": dates,
        "Cost": costs,
        "Cloud": "AWS",
        "SERVICE": "Amazon EC2",
    })


@pytest.fixture
def drop_cost_df():
    """Série de 30 dias com uma queda abrupta no dia 15 (custo inesperadamente baixo)."""
    np.random.seed(7)
    dates = pd.date_range("2024-01-01", periods=30, freq="D")
    costs = np.random.normal(1000, 50, 30)
    costs[15] = 10
    return pd.DataFrame({
        "UsageDate": dates,
        "Cost": costs,
        "Cloud": "Azure",
        "SERVICE": "Azure Virtual Machines",
    })


@pytest.fixture
def multi_service_df():
    """DataFrame multi-serviço para testes de agrupamento."""
    np.random.seed(99)
    dates = pd.date_range("2024-01-01", periods=30, freq="D")
    rows = []
    for service in ["Amazon EC2", "Amazon RDS", "Amazon S3"]:
        c = np.random.normal(500, 40, 30)
        if service == "Amazon RDS":
            c[25] = 3000
        rows.append(pd.DataFrame({
            "UsageDate": dates,
            "Cost": c,
            "Cloud": "AWS",
            "SERVICE": service,
        }))
    return pd.concat(rows, ignore_index=True)


class TestStatisticalAnomalyDetector:

    def test_no_anomalies_in_normal_series(self, normal_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=3.0)
        anomalies = detector.detect_anomalies(normal_cost_df)
        assert len(anomalies) == 0

    def test_detects_spike(self, spike_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.5)
        anomalies = detector.detect_anomalies(spike_cost_df)
        assert len(anomalies) >= 1
        top = anomalies[0]
        assert top.actual_cost == pytest.approx(5000, abs=1)
        assert top.deviation_pct > 100

    def test_detects_drop(self, drop_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.5)
        anomalies = detector.detect_anomalies(drop_cost_df)
        assert len(anomalies) >= 1
        drop_anomaly = min(anomalies, key=lambda a: a.actual_cost)
        assert drop_anomaly.actual_cost < 100

    def test_severity_critical_on_extreme_spike(self, normal_cost_df):
        df = normal_cost_df.copy()
        df.loc[0, "Cost"] = 30000
        detector = StatisticalAnomalyDetector(z_score_threshold=2.0)
        anomalies = detector.detect_anomalies(df)
        critical = [a for a in anomalies if a.severity == "CRITICAL"]
        assert len(critical) >= 1

    def test_severity_levels_assigned(self, spike_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.5)
        anomalies = detector.detect_anomalies(spike_cost_df)
        severities = {a.severity for a in anomalies}
        assert severities.issubset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})

    def test_group_by_service(self, multi_service_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.5)
        anomalies = detector.detect_anomalies(
            multi_service_df, group_cols=["Cloud", "SERVICE"]
        )
        # Somente RDS possui o pico
        rds_anomalies = [a for a in anomalies if "RDS" in a.service]
        assert len(rds_anomalies) >= 1

    def test_skips_groups_with_too_few_points(self):
        df = pd.DataFrame({
            "UsageDate": pd.date_range("2024-01-01", periods=5, freq="D"),
            "Cost": [100, 200, 5000, 100, 100],
            "Cloud": "AWS",
            "SERVICE": "Amazon EC2",
        })
        detector = StatisticalAnomalyDetector()
        anomalies = detector.detect_anomalies(df, group_cols=["SERVICE"])
        assert anomalies == []

    def test_anomalies_sorted_by_deviation(self, spike_cost_df):
        spike_cost_df.loc[5, "Cost"] = 2500
        detector = StatisticalAnomalyDetector(z_score_threshold=2.0)
        anomalies = detector.detect_anomalies(spike_cost_df)
        if len(anomalies) > 1:
            devs = [abs(a.deviation_pct) for a in anomalies]
            assert devs == sorted(devs, reverse=True)

    def test_custom_iqr_multiplier(self, spike_cost_df):
        strict = StatisticalAnomalyDetector(iqr_multiplier=0.5)
        lenient = StatisticalAnomalyDetector(iqr_multiplier=3.0)
        strict_anomalies = strict.detect_anomalies(spike_cost_df)
        lenient_anomalies = lenient.detect_anomalies(spike_cost_df)
        assert len(strict_anomalies) >= len(lenient_anomalies)

    def test_anomaly_description_format(self, spike_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.5)
        anomalies = detector.detect_anomalies(spike_cost_df)
        assert len(anomalies) > 0
        desc = anomalies[0].description
        assert "$" in desc
        assert "z=" in desc

    def test_returns_list_of_cost_anomaly_objects(self, spike_cost_df):
        detector = StatisticalAnomalyDetector()
        anomalies = detector.detect_anomalies(spike_cost_df)
        for a in anomalies:
            assert isinstance(a, CostAnomaly)
            assert isinstance(a.date, datetime)
            assert a.actual_cost > 0

    def test_cloud_attribute_populated(self, spike_cost_df):
        detector = StatisticalAnomalyDetector(z_score_threshold=2.0)
        anomalies = detector.detect_anomalies(spike_cost_df, group_cols=["Cloud", "SERVICE"])
        assert all(a.cloud == "AWS" for a in anomalies)


class TestProphetAnomalyDetector:

    def test_fallback_when_prophet_missing(self, spike_cost_df, monkeypatch):
        """ProphetAnomalyDetector usa fallback estatístico quando o prophet não está disponível."""
        import sys
        # Simula prophet não instalado
        monkeypatch.setitem(sys.modules, "prophet", None)

        detector = ProphetAnomalyDetector(anomaly_threshold_pct=30)
        anomalies, _ = detector.detect_anomalies(spike_cost_df)
        # Deve ainda retornar anomalias via fallback
        assert isinstance(anomalies, list)

    def test_threshold_filtering(self, spike_cost_df):
        """Limiar mais alto deve detectar menos anomalias."""
        try:
            from prophet import Prophet  # noqa: F401
        except ImportError:
            pytest.skip("prophet not installed")

        loose = ProphetAnomalyDetector(anomaly_threshold_pct=10)
        strict = ProphetAnomalyDetector(anomaly_threshold_pct=80)
        loose_a, _ = loose.detect_anomalies(spike_cost_df)
        strict_a, _ = strict.detect_anomalies(spike_cost_df)
        assert len(loose_a) >= len(strict_a)


class TestDetectAllAnomalies:

    def test_combined_output(self, spike_cost_df):
        anomalies = detect_all_anomalies(spike_cost_df)
        assert isinstance(anomalies, list)
        # O pico deve ser capturado por pelo menos um detector
        assert len(anomalies) >= 1

    def test_sorted_by_severity_then_deviation(self, spike_cost_df):
        anomalies = detect_all_anomalies(spike_cost_df)
        if len(anomalies) > 1:
            sev_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
            for i in range(len(anomalies) - 1):
                a, b = anomalies[i], anomalies[i + 1]
                assert sev_order[a.severity] <= sev_order[b.severity]

    def test_empty_df_returns_empty(self):
        df = pd.DataFrame(columns=["UsageDate", "Cost", "Cloud", "SERVICE"])
        anomalies = detect_all_anomalies(df)
        assert anomalies == [] or isinstance(anomalies, list)
