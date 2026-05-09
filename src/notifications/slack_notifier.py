"""Notificador Slack para alertas de orçamento, anomalias de custo e resumos semanais."""
import json
import logging
from datetime import datetime
from typing import Optional
import urllib.request
import urllib.error
import os

logger = logging.getLogger(__name__)


class SlackNotifier:
    """Envia notificações ricas no Slack para eventos de FinOps."""

    SEVERITY_COLORS = {
        "CRITICAL": "#d83b01",
        "HIGH":     "#ff8c00",
        "MEDIUM":   "#ffb900",
        "LOW":      "#107c10",
        "INFO":     "#0078d4",
    }

    def __init__(self, webhook_url: str = None, default_channel: str = "#finops-alerts"):
        self.webhook_url = webhook_url or os.environ.get("SLACK_WEBHOOK_URL", "")
        self.default_channel = default_channel
        if not self.webhook_url:
            logger.warning("SLACK_WEBHOOK_URL não definida — notificações Slack desativadas")

    def send_budget_alert(
        self,
        budget_name: str,
        cloud: str,
        current_spend: float,
        budget_limit: float,
        utilization_pct: float,
        period: str = "Monthly",
        channel: str = None,
    ) -> bool:
        """Envia um alerta de limite de orçamento."""
        if utilization_pct >= 100:
            severity = "CRITICAL"
            emoji = "🚨"
            message = f"Budget *{budget_name}* has been *EXCEEDED*!"
        elif utilization_pct >= 90:
            severity = "HIGH"
            emoji = "⚠️"
            message = f"Budget *{budget_name}* is at {utilization_pct:.1f}% — approaching limit"
        elif utilization_pct >= 75:
            severity = "MEDIUM"
            emoji = "📊"
            message = f"Budget *{budget_name}* is at {utilization_pct:.1f}%"
        else:
            severity = "LOW"
            emoji = "✅"
            message = f"Budget *{budget_name}* status update"

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": f"{emoji} Cloud Budget Alert — {cloud}"}
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": message},
                "fields": [
                    {"type": "mrkdwn", "text": f"*Cloud:*\n{cloud}"},
                    {"type": "mrkdwn", "text": f"*Period:*\n{period}"},
                    {"type": "mrkdwn", "text": f"*Current Spend:*\n${current_spend:,.2f}"},
                    {"type": "mrkdwn", "text": f"*Budget Limit:*\n${budget_limit:,.2f}"},
                    {"type": "mrkdwn", "text": f"*Utilization:*\n{utilization_pct:.1f}%"},
                    {"type": "mrkdwn", "text": f"*Remaining:*\n${max(0, budget_limit - current_spend):,.2f}"},
                ],
            },
            self._progress_bar_block(utilization_pct),
            {"type": "divider"},
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": f"FinOps Cloud Optimizer • {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC"}]
            },
        ]

        return self._send(
            blocks=blocks,
            text=f"{emoji} {cloud} budget alert: {budget_name} at {utilization_pct:.1f}%",
            color=self.SEVERITY_COLORS[severity],
            channel=channel or self.default_channel,
        )

    def send_anomaly_alert(self, anomalies: list, channel: str = None) -> bool:
        """Envia notificação de anomalia de custo com as N principais anomalias."""
        if not anomalies:
            return True

        critical = [a for a in anomalies if getattr(a, "severity", "") == "CRITICAL"]
        high = [a for a in anomalies if getattr(a, "severity", "") == "HIGH"]
        total_extra = sum(
            max(0, getattr(a, "actual_cost", 0) - getattr(a, "expected_cost", 0))
            for a in anomalies
        )

        emoji = "🚨" if critical else ("⚠️" if high else "📊")
        severity = "CRITICAL" if critical else ("HIGH" if high else "MEDIUM")

        anomaly_lines = []
        for a in anomalies[:5]:
            dev = getattr(a, "deviation_pct", 0)
            sign = "+" if dev > 0 else ""
            anomaly_lines.append(
                f"• *{getattr(a,'cloud','')} / {getattr(a,'service','')}*: "
                f"${getattr(a,'actual_cost',0):,.2f} vs expected ${getattr(a,'expected_cost',0):,.2f} "
                f"({sign}{dev:.1f}%) — `{getattr(a,'severity','')}`"
            )

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": f"{emoji} Cost Anomalies Detected"}
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{len(anomalies)} anomalies* detected — "
                        f"*{len(critical)} critical*, *{len(high)} high*\n"
                        f"Estimated excess spend: *${total_extra:,.2f}*\n\n"
                        + "\n".join(anomaly_lines)
                    ),
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "View Full Report"},
                        "url": "http://localhost:3000/d/finops-overview",
                        "style": "primary",
                    }
                ],
            },
        ]

        return self._send(
            blocks=blocks,
            text=f"{emoji} {len(anomalies)} cost anomalies detected (${total_extra:,.2f} excess)",
            color=self.SEVERITY_COLORS[severity],
            channel=channel or self.default_channel,
        )

    def send_weekly_summary(
        self,
        total_spend: float,
        prev_spend: float,
        top_services: list[dict],
        savings_achieved: float,
        open_recommendations: int,
        channel: str = None,
    ) -> bool:
        """Envia o resumo semanal de FinOps."""
        delta = total_spend - prev_spend
        delta_pct = (delta / prev_spend * 100) if prev_spend > 0 else 0
        trend_emoji = "📈" if delta > 0 else ("📉" if delta < 0 else "➡️")

        services_text = "\n".join(
            f"• *{s.get('service', 'N/A')}* ({s.get('cloud', '')}): ${s.get('cost', 0):,.2f}"
            for s in top_services[:5]
        )

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "📅 Weekly FinOps Summary"}
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Total Spend (7d):*\n${total_spend:,.2f}"},
                    {"type": "mrkdwn", "text": f"*vs Prior Week:*\n{trend_emoji} {delta_pct:+.1f}% (${delta:+,.2f})"},
                    {"type": "mrkdwn", "text": f"*Savings Achieved:*\n💰 ${savings_achieved:,.2f}"},
                    {"type": "mrkdwn", "text": f"*Open Recommendations:*\n🎯 {open_recommendations}"},
                ],
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Top Services:*\n{services_text}"},
            },
            {"type": "divider"},
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "FinOps Cloud Optimizer • Weekly digest"}
                ],
            },
        ]

        return self._send(
            blocks=blocks,
            text=f"📅 Weekly cloud spend: ${total_spend:,.2f} ({delta_pct:+.1f}% vs last week)",
            color=self.SEVERITY_COLORS["INFO"],
            channel=channel or self.default_channel,
        )

    def send_waste_alert(self, waste_items: list, channel: str = None) -> bool:
        """Alerta sobre recursos de desperdício recém-detectados."""
        if not waste_items:
            return True

        total_waste = sum(getattr(w, "estimated_monthly_cost", 0) for w in waste_items)
        lines = []
        for w in waste_items[:8]:
            lines.append(
                f"• *{getattr(w,'resource_type','')}* `{getattr(w,'resource_name','')}` "
                f"({getattr(w,'cloud','')}/{getattr(w,'region','')}) — "
                f"${getattr(w,'estimated_monthly_cost',0):,.2f}/mo"
            )

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "🗑️ Cloud Waste Detected"}
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{len(waste_items)} idle/unattached resources* found\n"
                        f"Total monthly waste: *${total_waste:,.2f}* (${total_waste*12:,.2f}/year)\n\n"
                        + "\n".join(lines)
                    ),
                },
            },
        ]

        return self._send(
            blocks=blocks,
            text=f"🗑️ {len(waste_items)} waste resources detected — ${total_waste:,.2f}/month",
            color=self.SEVERITY_COLORS["MEDIUM"],
            channel=channel or self.default_channel,
        )

    def _send(self, blocks: list, text: str, color: str = None, channel: str = None) -> bool:
        """Envia o payload para o webhook do Slack."""
        if not self.webhook_url:
            logger.debug(f"Slack desativado — enviaria: {text}")
            return False

        payload = {
            "channel": channel or self.default_channel,
            "username": "FinOps Bot",
            "icon_emoji": ":moneybag:",
            "text": text,
            "attachments": [
                {
                    "color": color or self.SEVERITY_COLORS["INFO"],
                    "blocks": blocks,
                    "fallback": text,
                }
            ],
        }

        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                self.webhook_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    logger.info(f"Notificação Slack enviada: {text[:60]}")
                    return True
                logger.warning(f"Slack retornou status {resp.status}")
                return False
        except urllib.error.URLError as e:
            logger.error(f"Falha no envio ao Slack: {e}")
            return False

    @staticmethod
    def _progress_bar_block(pct: float) -> dict:
        filled = int(min(100, pct) / 5)
        bar = "█" * filled + "░" * (20 - filled)
        return {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"`{bar}` {pct:.1f}%"},
        }
