"""Gerador de relatório executivo de custos: HTML + PDF com gráficos e recomendações."""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
from dataclasses import dataclass
import logging
import base64
import io

logger = logging.getLogger(__name__)


@dataclass
class ReportConfig:
    """Configuração para a geração de relatórios."""
    title: str = "Cloud FinOps Executive Report"
    company: str = "Cloud Operations"
    period_days: int = 30
    output_dir: str = "reports/output"
    include_charts: bool = True
    currency: str = "USD"
    logo_path: str = None


class CostReportGenerator:
    """Gera relatórios executivos de custo em HTML e PDF."""

    CSS = """
    <style>
      * { box-sizing: border-box; margin: 0; padding: 0; }
      body { font-family: 'Segoe UI', Arial, sans-serif; color: #1a1a2e; background: #f0f2f5; }
      .container { max-width: 1200px; margin: 0 auto; padding: 24px; }
      .header { background: linear-gradient(135deg, #0078d4 0%, #005a9e 100%);
                color: white; padding: 40px; border-radius: 12px; margin-bottom: 32px; }
      .header h1 { font-size: 2.2rem; font-weight: 700; }
      .header .subtitle { opacity: 0.85; margin-top: 8px; font-size: 1rem; }
      .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
                  gap: 16px; margin-bottom: 32px; }
      .kpi-card { background: white; border-radius: 10px; padding: 24px;
                  box-shadow: 0 2px 8px rgba(0,0,0,0.08); border-left: 4px solid #0078d4; }
      .kpi-card.savings { border-left-color: #107c10; }
      .kpi-card.warning { border-left-color: #d83b01; }
      .kpi-card.neutral  { border-left-color: #8a8886; }
      .kpi-value { font-size: 2rem; font-weight: 700; color: #0078d4; }
      .kpi-card.savings .kpi-value { color: #107c10; }
      .kpi-card.warning .kpi-value { color: #d83b01; }
      .kpi-label { font-size: 0.8rem; color: #666; text-transform: uppercase;
                   letter-spacing: 0.5px; margin-top: 4px; }
      .section { background: white; border-radius: 10px; padding: 28px;
                 margin-bottom: 24px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }
      .section h2 { font-size: 1.3rem; color: #1a1a2e; margin-bottom: 20px;
                    padding-bottom: 12px; border-bottom: 2px solid #f0f2f5; }
      table { width: 100%; border-collapse: collapse; }
      th { background: #f0f2f5; text-align: left; padding: 10px 14px;
           font-size: 0.8rem; text-transform: uppercase; color: #666; }
      td { padding: 10px 14px; border-bottom: 1px solid #f0f2f5; font-size: 0.9rem; }
      tr:last-child td { border-bottom: none; }
      tr:hover td { background: #fafafa; }
      .badge { display: inline-block; padding: 2px 10px; border-radius: 12px;
               font-size: 0.75rem; font-weight: 600; }
      .badge-critical { background: #fde7e9; color: #d83b01; }
      .badge-high    { background: #fff4ce; color: #8a6600; }
      .badge-medium  { background: #dff6dd; color: #107c10; }
      .badge-low     { background: #f0f2f5; color: #666; }
      .chart-placeholder { background: #f0f2f5; border-radius: 8px; height: 280px;
                           display: flex; align-items: center; justify-content: center;
                           color: #999; font-size: 0.9rem; margin: 16px 0; }
      .footer { text-align: center; color: #999; font-size: 0.8rem; margin-top: 40px;
                padding: 20px; }
      .savings-highlight { background: linear-gradient(135deg, #dff6dd, #f0fff0);
                           border: 1px solid #107c10; border-radius: 8px; padding: 20px;
                           margin: 16px 0; }
      .cloud-pill { display: inline-block; padding: 2px 8px; border-radius: 4px;
                    font-size: 0.75rem; font-weight: 600; margin-right: 4px; }
      .pill-aws   { background: #ff9900; color: white; }
      .pill-azure { background: #0078d4; color: white; }
      .pill-oci   { background: #f80000; color: white; }
    </style>
    """

    def __init__(self, config: ReportConfig = None):
        self.config = config or ReportConfig()
        Path(self.config.output_dir).mkdir(parents=True, exist_ok=True)

    def generate_html_report(
        self,
        cost_df: pd.DataFrame,
        recommendations_df: pd.DataFrame = None,
        anomalies: list = None,
        waste_df: pd.DataFrame = None,
    ) -> str:
        """Gera o relatório executivo completo em HTML."""
        now = datetime.utcnow()
        period_start = now - timedelta(days=self.config.period_days)

        kpis = self._compute_kpis(cost_df, recommendations_df, waste_df)
        top_services_html = self._top_services_table(cost_df)
        cloud_breakdown_html = self._cloud_breakdown_table(cost_df)
        recommendations_html = self._recommendations_table(recommendations_df)
        anomalies_html = self._anomalies_table(anomalies)
        waste_html = self._waste_table(waste_df)

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{self.config.title}</title>
  {self.CSS}
</head>
<body>
<div class="container">

  <div class="header">
    <h1>☁️ {self.config.title}</h1>
    <div class="subtitle">
      {self.config.company} &nbsp;|&nbsp;
      Period: {period_start.strftime('%b %d')} – {now.strftime('%b %d, %Y')} &nbsp;|&nbsp;
      Generated: {now.strftime('%Y-%m-%d %H:%M')} UTC
    </div>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-value">${kpis['total_spend']:,.0f}</div>
      <div class="kpi-label">Total Cloud Spend ({self.config.period_days}d)</div>
    </div>
    <div class="kpi-card savings">
      <div class="kpi-value">${kpis['potential_savings']:,.0f}</div>
      <div class="kpi-label">Potential Monthly Savings</div>
    </div>
    <div class="kpi-card warning">
      <div class="kpi-value">${kpis['waste_cost']:,.0f}</div>
      <div class="kpi-label">Identified Waste / Month</div>
    </div>
    <div class="kpi-card neutral">
      <div class="kpi-value">{kpis['rec_count']}</div>
      <div class="kpi-label">Actionable Recommendations</div>
    </div>
    <div class="kpi-card neutral">
      <div class="kpi-value">{kpis['anomaly_count']}</div>
      <div class="kpi-label">Cost Anomalies Detected</div>
    </div>
    <div class="kpi-card savings">
      <div class="kpi-value">${kpis['annual_savings']:,.0f}</div>
      <div class="kpi-label">Estimated Annual Savings</div>
    </div>
  </div>

  {self._savings_highlight(kpis)}

  <div class="section">
    <h2>☁️ Spend by Cloud Provider</h2>
    {cloud_breakdown_html}
  </div>

  <div class="section">
    <h2>📊 Top Services by Spend</h2>
    {top_services_html}
  </div>

  <div class="section">
    <h2>🎯 Top Recommendations by Priority</h2>
    {recommendations_html}
  </div>

  <div class="section">
    <h2>⚠️ Cost Anomalies</h2>
    {anomalies_html}
  </div>

  <div class="section">
    <h2>🗑️ Waste Resources</h2>
    {waste_html}
  </div>

  <div class="footer">
    <p>Generated by <strong>FinOps Cloud Optimizer</strong> &nbsp;|&nbsp;
       Author: Leandro Oliveira Moraes &nbsp;|&nbsp;
       {now.strftime('%Y')}</p>
  </div>

</div>
</body>
</html>"""

        output_path = Path(self.config.output_dir) / f"finops-report-{now.strftime('%Y%m%d')}.html"
        output_path.write_text(html, encoding="utf-8")
        logger.info(f"HTML report saved: {output_path}")
        return str(output_path)

    def generate_pdf_report(self, html_path: str) -> str:
        """Converte o relatório HTML em PDF usando weasyprint."""
        try:
            from weasyprint import HTML
            pdf_path = html_path.replace(".html", ".pdf")
            HTML(filename=html_path).write_pdf(pdf_path)
            logger.info(f"Relatório PDF salvo: {pdf_path}")
            return pdf_path
        except ImportError:
            logger.warning("weasyprint não instalado — geração de PDF ignorada. Instale com: pip install weasyprint")
            return html_path

    def _compute_kpis(self, cost_df, rec_df, waste_df) -> dict:
        total_spend = cost_df["Cost"].sum() if cost_df is not None and not cost_df.empty else 0
        potential_savings = rec_df["monthly_savings"].sum() if rec_df is not None and not rec_df.empty else 0
        waste_cost = waste_df["estimated_monthly_cost"].sum() if waste_df is not None and not waste_df.empty else 0
        rec_count = len(rec_df) if rec_df is not None else 0
        return {
            "total_spend": total_spend,
            "potential_savings": potential_savings,
            "annual_savings": potential_savings * 12,
            "waste_cost": waste_cost,
            "rec_count": rec_count,
            "anomaly_count": 0,
        }

    def _savings_highlight(self, kpis: dict) -> str:
        if kpis["potential_savings"] <= 0:
            return ""
        pct = (kpis["potential_savings"] / max(1, kpis["total_spend"] / self.config.period_days * 30)) * 100
        return f"""
        <div class="savings-highlight">
          <strong>💡 Optimization Opportunity:</strong>
          Implementing all recommendations could reduce cloud spend by
          <strong>${kpis['potential_savings']:,.0f}/month ({pct:.1f}%)</strong>,
          saving <strong>${kpis['annual_savings']:,.0f} annually</strong>.
        </div>"""

    def _top_services_table(self, df: pd.DataFrame) -> str:
        if df is None or df.empty:
            return "<p>No data available.</p>"

        service_col = "SERVICE" if "SERVICE" in df.columns else (
            "ServiceName" if "ServiceName" in df.columns else None
        )
        cloud_col = "Cloud" if "Cloud" in df.columns else None

        if not service_col:
            return "<p>Service dimension not available.</p>"

        group_cols = [c for c in [cloud_col, service_col] if c]
        top = df.groupby(group_cols)["Cost"].sum().reset_index().nlargest(10, "Cost")

        rows = ""
        total = top["Cost"].sum()
        for _, row in top.iterrows():
            cost = row["Cost"]
            pct = (cost / total * 100) if total > 0 else 0
            cloud = row.get(cloud_col, "") if cloud_col else ""
            pill = f'<span class="cloud-pill pill-{cloud.lower()}">{cloud}</span>' if cloud else ""
            rows += f"""<tr>
              <td>{pill} {row[service_col]}</td>
              <td>${cost:,.2f}</td>
              <td>{pct:.1f}%</td>
              <td>
                <div style="background:#e8e8e8;border-radius:4px;height:8px;width:100%">
                  <div style="background:#0078d4;width:{min(100,pct):.0f}%;height:8px;border-radius:4px"></div>
                </div>
              </td>
            </tr>"""

        return f"""<table>
          <thead><tr><th>Service</th><th>Cost</th><th>% of Total</th><th>Share</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>"""

    def _cloud_breakdown_table(self, df: pd.DataFrame) -> str:
        if df is None or df.empty or "Cloud" not in df.columns:
            return "<p>No data available.</p>"

        breakdown = df.groupby("Cloud")["Cost"].sum().reset_index().sort_values("Cost", ascending=False)
        total = breakdown["Cost"].sum()
        rows = ""
        for _, row in breakdown.iterrows():
            pct = (row["Cost"] / total * 100) if total > 0 else 0
            rows += f"<tr><td>{row['Cloud']}</td><td>${row['Cost']:,.2f}</td><td>{pct:.1f}%</td></tr>"

        return f"""<table>
          <thead><tr><th>Cloud</th><th>Spend</th><th>Share</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>"""

    def _recommendations_table(self, df: pd.DataFrame) -> str:
        if df is None or df.empty:
            return "<p>No recommendations generated.</p>"

        rows = ""
        for _, row in df.head(15).iterrows():
            effort_color = {"LOW": "medium", "MEDIUM": "high", "HIGH": "critical"}.get(row.get("effort", ""), "low")
            rows += f"""<tr>
              <td><span class="badge badge-{row.get('category','').lower()[:6]}">{row.get('category','')}</span></td>
              <td>{row.get('cloud','')}</td>
              <td>{row.get('title','')[:70]}</td>
              <td><strong>${row.get('monthly_savings', 0):,.0f}</strong></td>
              <td><span class="badge badge-{effort_color}">{row.get('effort','')}</span></td>
              <td>{row.get('priority_score', 0):.0f}</td>
            </tr>"""

        return f"""<table>
          <thead><tr><th>Category</th><th>Cloud</th><th>Recommendation</th>
          <th>Monthly Savings</th><th>Effort</th><th>Priority</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>"""

    def _anomalies_table(self, anomalies: list) -> str:
        if not anomalies:
            return "<p>No anomalies detected in the selected period.</p>"
        rows = ""
        for a in anomalies[:10]:
            sev = getattr(a, "severity", "LOW")
            badge_cls = {"CRITICAL": "critical", "HIGH": "high", "MEDIUM": "medium", "LOW": "low"}.get(sev, "low")
            rows += f"""<tr>
              <td>{getattr(a, 'date', '').strftime('%Y-%m-%d') if hasattr(getattr(a,'date',''),'strftime') else ''}</td>
              <td>{getattr(a, 'cloud', '')}</td>
              <td>{getattr(a, 'service', '')}</td>
              <td>${getattr(a, 'actual_cost', 0):,.2f}</td>
              <td>${getattr(a, 'expected_cost', 0):,.2f}</td>
              <td><span class="badge badge-{badge_cls}">{sev}</span></td>
            </tr>"""
        return f"""<table>
          <thead><tr><th>Date</th><th>Cloud</th><th>Service</th>
          <th>Actual</th><th>Expected</th><th>Severity</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>"""

    def _waste_table(self, df: pd.DataFrame) -> str:
        if df is None or df.empty:
            return "<p>No waste resources detected.</p>"
        rows = ""
        for _, row in df.head(15).iterrows():
            rows += f"""<tr>
              <td>{row.get('cloud','')}</td>
              <td>{row.get('resource_type','')}</td>
              <td>{row.get('resource_name','')}</td>
              <td>${row.get('estimated_monthly_cost', 0):,.2f}</td>
              <td>{row.get('waste_reason','')[:60]}</td>
            </tr>"""
        return f"""<table>
          <thead><tr><th>Cloud</th><th>Type</th><th>Resource</th>
          <th>Monthly Cost</th><th>Reason</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>"""


if __name__ == "__main__":
    np.random.seed(42)
    dates = pd.date_range("2024-01-01", periods=30, freq="D")
    df = pd.DataFrame({
        "UsageDate": np.tile(dates, 4),
        "Cost": np.random.normal(800, 120, 120),
        "Cloud": (["AWS"] * 30 + ["Azure"] * 30 + ["AWS"] * 30 + ["Azure"] * 30),
        "SERVICE": (
            ["Amazon EC2"] * 30 + ["Azure Virtual Machines"] * 30 +
            ["Amazon RDS"] * 30 + ["Azure SQL Database"] * 30
        ),
    })

    config = ReportConfig(title="FinOps Executive Report", company="Cloud Corp", period_days=30)
    generator = CostReportGenerator(config)
    html_path = generator.generate_html_report(cost_df=df)
    print(f"Report generated: {html_path}")
