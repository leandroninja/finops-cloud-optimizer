"""Notificador para Microsoft Teams usando Adaptive Cards para alertas de FinOps."""
import json
import logging
from datetime import datetime
import urllib.request
import urllib.error
import os

logger = logging.getLogger(__name__)


class TeamsNotifier:
    """Envia notificações via Adaptive Card para canais do Microsoft Teams."""

    SEVERITY_COLORS = {
        "CRITICAL": "attention",
        "HIGH":     "warning",
        "MEDIUM":   "accent",
        "LOW":      "good",
        "INFO":     "default",
    }

    def __init__(self, webhook_url: str = None):
        self.webhook_url = webhook_url or os.environ.get("TEAMS_WEBHOOK_URL", "")
        if not self.webhook_url:
            logger.warning("TEAMS_WEBHOOK_URL não definida — notificações Teams desativadas")

    def send_budget_alert(
        self,
        budget_name: str,
        cloud: str,
        current_spend: float,
        budget_limit: float,
        utilization_pct: float,
        period: str = "Monthly",
    ) -> bool:
        """Envia alerta de limite de orçamento como Adaptive Card."""
        if utilization_pct >= 100:
            severity = "CRITICAL"
            icon = "🚨"
            status_text = "EXCEEDED"
        elif utilization_pct >= 90:
            severity = "HIGH"
            icon = "⚠️"
            status_text = "CRITICAL THRESHOLD"
        elif utilization_pct >= 75:
            severity = "MEDIUM"
            icon = "📊"
            status_text = "WARNING THRESHOLD"
        else:
            severity = "LOW"
            icon = "✅"
            status_text = "WITHIN BUDGET"

        color = self.SEVERITY_COLORS[severity]
        remaining = max(0, budget_limit - current_spend)
        bar_width = min(100, int(utilization_pct))

        card = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": [
                            {
                                "type": "TextBlock",
                                "text": f"{icon} Cloud Budget Alert",
                                "weight": "Bolder",
                                "size": "Large",
                                "color": color,
                            },
                            {
                                "type": "FactSet",
                                "facts": [
                                    {"title": "Cloud", "value": cloud},
                                    {"title": "Budget", "value": budget_name},
                                    {"title": "Period", "value": period},
                                    {"title": "Status", "value": status_text},
                                    {"title": "Current Spend", "value": f"${current_spend:,.2f}"},
                                    {"title": "Budget Limit", "value": f"${budget_limit:,.2f}"},
                                    {"title": "Utilization", "value": f"{utilization_pct:.1f}%"},
                                    {"title": "Remaining", "value": f"${remaining:,.2f}"},
                                ],
                            },
                            {
                                "type": "TextBlock",
                                "text": f"Progress: {'█' * (bar_width // 5)}{'░' * (20 - bar_width // 5)} {utilization_pct:.1f}%",
                                "fontType": "Monospace",
                            },
                        ],
                        "actions": [
                            {
                                "type": "Action.OpenUrl",
                                "title": "View Dashboard",
                                "url": "http://localhost:3000",
                            }
                        ],
                    },
                }
            ],
        }

        return self._send(card, f"{icon} Budget Alert: {budget_name} at {utilization_pct:.1f}%")

    def send_anomaly_alert(self, anomalies: list) -> bool:
        """Envia Adaptive Card de anomalia de custo."""
        if not anomalies:
            return True

        critical_count = sum(1 for a in anomalies if getattr(a, "severity", "") == "CRITICAL")
        high_count = sum(1 for a in anomalies if getattr(a, "severity", "") == "HIGH")
        total_extra = sum(
            max(0, getattr(a, "actual_cost", 0) - getattr(a, "expected_cost", 0))
            for a in anomalies
        )

        severity = "CRITICAL" if critical_count > 0 else ("HIGH" if high_count > 0 else "MEDIUM")
        color = self.SEVERITY_COLORS[severity]

        facts = []
        for a in anomalies[:6]:
            dev = getattr(a, "deviation_pct", 0)
            facts.append({
                "title": f"{getattr(a,'cloud','')} / {getattr(a,'service','')}",
                "value": f"${getattr(a,'actual_cost',0):,.2f} ({dev:+.1f}%) [{getattr(a,'severity','')}]",
            })

        card = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": [
                            {
                                "type": "TextBlock",
                                "text": "⚠️ Cost Anomalies Detected",
                                "weight": "Bolder",
                                "size": "Large",
                                "color": color,
                            },
                            {
                                "type": "FactSet",
                                "facts": [
                                    {"title": "Total Anomalies", "value": str(len(anomalies))},
                                    {"title": "Critical", "value": str(critical_count)},
                                    {"title": "High", "value": str(high_count)},
                                    {"title": "Excess Spend", "value": f"${total_extra:,.2f}"},
                                ],
                            },
                            {"type": "TextBlock", "text": "**Top Anomalies:**", "weight": "Bolder"},
                            {"type": "FactSet", "facts": facts},
                        ],
                        "actions": [
                            {
                                "type": "Action.OpenUrl",
                                "title": "Investigate in Grafana",
                                "url": "http://localhost:3000/d/cost-anomalies",
                            }
                        ],
                    },
                }
            ],
        }

        return self._send(card, f"⚠️ {len(anomalies)} cost anomalies detected — ${total_extra:,.2f} excess")

    def send_weekly_summary(
        self,
        total_spend: float,
        prev_spend: float,
        top_services: list[dict],
        savings_achieved: float,
        open_recommendations: int,
    ) -> bool:
        """Envia o card de resumo semanal."""
        delta = total_spend - prev_spend
        delta_pct = (delta / prev_spend * 100) if prev_spend > 0 else 0
        trend = "📈" if delta > 0 else ("📉" if delta < 0 else "➡️")

        service_facts = [
            {
                "title": f"{s.get('cloud', '')} / {s.get('service', 'N/A')}",
                "value": f"${s.get('cost', 0):,.2f}",
            }
            for s in top_services[:5]
        ]

        card = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": [
                            {
                                "type": "TextBlock",
                                "text": "📅 Weekly FinOps Summary",
                                "weight": "Bolder",
                                "size": "Large",
                            },
                            {
                                "type": "FactSet",
                                "facts": [
                                    {"title": "Week Spend", "value": f"${total_spend:,.2f}"},
                                    {"title": "vs Prior Week", "value": f"{trend} {delta_pct:+.1f}% (${delta:+,.2f})"},
                                    {"title": "Savings Achieved", "value": f"💰 ${savings_achieved:,.2f}"},
                                    {"title": "Open Recommendations", "value": f"🎯 {open_recommendations}"},
                                ],
                            },
                            {"type": "TextBlock", "text": "**Top Services:**", "weight": "Bolder"},
                            {"type": "FactSet", "facts": service_facts},
                        ],
                    },
                }
            ],
        }

        return self._send(card, f"📅 Weekly cloud spend: ${total_spend:,.2f} ({delta_pct:+.1f}%)")

    def _send(self, payload: dict, fallback_text: str) -> bool:
        """Envia o payload do Adaptive Card via POST para o webhook do Teams."""
        if not self.webhook_url:
            logger.debug(f"Teams desativado — enviaria: {fallback_text}")
            return False

        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                self.webhook_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode()
                if resp.status == 200 and body.strip() == "1":
                    logger.info(f"Notificação Teams enviada: {fallback_text[:60]}")
                    return True
                logger.warning(f"Teams retornou status {resp.status}: {body[:100]}")
                return False
        except urllib.error.URLError as e:
            logger.error(f"Falha no envio ao Teams: {e}")
            return False
