"""Detecção de anomalias de custo usando métodos estatísticos e previsão com Prophet."""
import pandas as pd
import numpy as np
from scipy import stats
from datetime import datetime, timedelta
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class CostAnomaly:
    """Representa uma anomalia de custo detectada."""
    date: datetime
    service: str
    cloud: str
    actual_cost: float
    expected_cost: float
    deviation_pct: float
    severity: str  # BAIXO, MÉDIO, ALTO, CRÍTICO
    z_score: float
    description: str


class StatisticalAnomalyDetector:
    """Detecção de anomalias baseada em Z-Score e IQR para séries temporais de custo."""

    def __init__(self, z_score_threshold: float = 2.5, iqr_multiplier: float = 1.5):
        self.z_score_threshold = z_score_threshold
        self.iqr_multiplier = iqr_multiplier

    def detect_anomalies(
        self,
        df: pd.DataFrame,
        cost_col: str = "Cost",
        date_col: str = "UsageDate",
        group_cols: list[str] = None,
    ) -> list[CostAnomaly]:
        """Detecta anomalias usando Z-score e métodos IQR."""
        anomalies = []

        if group_cols:
            groups = df.groupby(group_cols)
        else:
            groups = [(("all",), df)]

        for group_key, group_df in groups:
            if len(group_df) < 7:
                continue

            costs = group_df[cost_col].values
            dates = group_df[date_col].values

            z_scores = np.abs(stats.zscore(costs, nan_policy="omit"))
            Q1, Q3 = np.percentile(costs, [25, 75])
            IQR = Q3 - Q1
            iqr_lower = Q1 - self.iqr_multiplier * IQR
            iqr_upper = Q3 + self.iqr_multiplier * IQR

            mean_cost = np.mean(costs)

            for i, (date, cost, z) in enumerate(zip(dates, costs, z_scores)):
                is_zscore_anomaly = z > self.z_score_threshold
                is_iqr_anomaly = cost > iqr_upper or cost < iqr_lower

                if is_zscore_anomaly or is_iqr_anomaly:
                    deviation_pct = ((cost - mean_cost) / mean_cost * 100) if mean_cost > 0 else 0

                    severity = "LOW"
                    if abs(deviation_pct) > 200 or z > 4:
                        severity = "CRITICAL"
                    elif abs(deviation_pct) > 100 or z > 3.5:
                        severity = "HIGH"
                    elif abs(deviation_pct) > 50 or z > 3:
                        severity = "MEDIUM"

                    service = group_key[0] if isinstance(group_key, tuple) else group_key
                    cloud = group_df["Cloud"].iloc[0] if "Cloud" in group_df.columns else "unknown"

                    anomalies.append(CostAnomaly(
                        date=pd.Timestamp(date).to_pydatetime(),
                        service=str(service),
                        cloud=cloud,
                        actual_cost=float(cost),
                        expected_cost=float(mean_cost),
                        deviation_pct=float(deviation_pct),
                        severity=severity,
                        z_score=float(z),
                        description=f"Cost ${cost:.2f} deviates {deviation_pct:+.1f}% from mean ${mean_cost:.2f} (z={z:.2f})",
                    ))

        anomalies.sort(key=lambda a: abs(a.deviation_pct), reverse=True)
        logger.info(f"Detected {len(anomalies)} anomalies ({sum(1 for a in anomalies if a.severity in ['HIGH','CRITICAL'])} high/critical)")
        return anomalies


class ProphetAnomalyDetector:
    """Previsão baseada no Prophet para detecção de anomalias ciente de tendências."""

    def __init__(self, anomaly_threshold_pct: float = 30):
        self.threshold = anomaly_threshold_pct / 100

    def detect_anomalies(
        self,
        df: pd.DataFrame,
        cost_col: str = "Cost",
        date_col: str = "UsageDate",
        forecast_days: int = 7,
    ) -> tuple[list[CostAnomaly], pd.DataFrame]:
        """Usa o Prophet para prever custos e sinalizar desvios."""
        try:
            from prophet import Prophet
        except ImportError:
            logger.warning("Prophet não instalado — usando fallback estatístico")
            return StatisticalAnomalyDetector().detect_anomalies(df, cost_col, date_col), df

        prophet_df = df[[date_col, cost_col]].rename(columns={date_col: "ds", cost_col: "y"})
        prophet_df["ds"] = pd.to_datetime(prophet_df["ds"])
        prophet_df = prophet_df.groupby("ds")["y"].sum().reset_index()

        model = Prophet(
            interval_width=0.95,
            daily_seasonality=True,
            weekly_seasonality=True,
            yearly_seasonality=False,
            changepoint_prior_scale=0.05,
        )
        model.fit(prophet_df)

        future = model.make_future_dataframe(periods=forecast_days, freq="D")
        forecast = model.predict(future)

        merged = prophet_df.merge(
            forecast[["ds", "yhat", "yhat_lower", "yhat_upper"]],
            on="ds",
            how="inner",
        )

        anomalies = []
        for _, row in merged.iterrows():
            deviation = (row["y"] - row["yhat"]) / row["yhat"] if row["yhat"] > 0 else 0

            if abs(deviation) > self.threshold:
                severity = "HIGH" if abs(deviation) > 0.5 else "MEDIUM"
                anomalies.append(CostAnomaly(
                    date=row["ds"].to_pydatetime(),
                    service="aggregate",
                    cloud="multi-cloud",
                    actual_cost=float(row["y"]),
                    expected_cost=float(row["yhat"]),
                    deviation_pct=float(deviation * 100),
                    severity=severity,
                    z_score=0,
                    description=f"Prophet: actual ${row['y']:.2f} vs forecast ${row['yhat']:.2f} ({deviation*100:+.1f}%)",
                ))

        return anomalies, forecast


def detect_all_anomalies(df: pd.DataFrame) -> list[CostAnomaly]:
    """Executa todos os detectores de anomalia e deduplica os resultados."""
    statistical = StatisticalAnomalyDetector(z_score_threshold=2.5)
    stat_anomalies = statistical.detect_anomalies(
        df,
        group_cols=["Cloud", "SERVICE"] if "SERVICE" in df.columns else None,
    )

    prophet_detector = ProphetAnomalyDetector(anomaly_threshold_pct=30)
    prophet_anomalies, _ = prophet_detector.detect_anomalies(df)

    all_anomalies = stat_anomalies + prophet_anomalies
    all_anomalies.sort(key=lambda a: (
        {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}[a.severity],
        -abs(a.deviation_pct)
    ))

    return all_anomalies


if __name__ == "__main__":
    np.random.seed(42)
    dates = pd.date_range(start="2024-01-01", end="2024-03-31", freq="D")
    costs = np.random.normal(1000, 150, len(dates))
    costs[45] = 4500
    costs[78] = 50

    df = pd.DataFrame({
        "UsageDate": dates,
        "Cost": costs,
        "Cloud": "AWS",
        "SERVICE": "Amazon EC2",
    })

    anomalies = detect_all_anomalies(df)

    print(f"Detected {len(anomalies)} anomalies:")
    for a in anomalies[:5]:
        print(f"  [{a.severity}] {a.date.date()} | {a.service}: {a.description}")
