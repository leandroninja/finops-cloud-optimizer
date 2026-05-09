# FinOps Cloud Optimizer

![Azure](https://img.shields.io/badge/Azure-Cost_Management-0089D6?logo=microsoft-azure)
![AWS](https://img.shields.io/badge/AWS-Cost_Explorer-FF9900?logo=amazon-aws)
![Oracle](https://img.shields.io/badge/Oracle_Cloud-Cost_Analysis-F80000?logo=oracle)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-REST_API-009688?logo=fastapi)
![Grafana](https://img.shields.io/badge/Grafana-Dashboards-F46800?logo=grafana)
![Licença](https://img.shields.io/badge/Licença-MIT-green)

> Plataforma de **automação FinOps multi-cloud** que coleta, analisa e otimiza gastos em **Azure**, **AWS** e **Oracle Cloud**. Entrega recomendações acionáveis de redução de custos, detecta desperdícios, prevê anomalias e gera visibilidade executiva via dashboards Grafana.

---

## Arquitetura

```
┌──────────────────────────────────────────────────────────────────────┐
│                        COLETA DE DADOS                               │
│                                                                      │
│  ┌──────────────┐   ┌──────────────┐   ┌────────────────────────┐  │
│  │ Azure Cost   │   │ AWS Cost     │   │  OCI Usage &           │  │
│  │ Management   │   │ Explorer     │   │  Cost Reports          │  │
│  │ API          │   │ API (boto3)  │   │  (OCI Python SDK)      │  │
│  └──────┬───────┘   └──────┬───────┘   └───────────┬────────────┘  │
│         └──────────────────┴───────────────────────┘               │
│                             │                                        │
│                    ┌────────▼────────┐                              │
│                    │  PostgreSQL     │                               │
│                    │  Cost Store     │                               │
│                    └────────┬────────┘                               │
└────────────────────────────┼────────────────────────────────────────┘
                              │
┌────────────────────────────▼────────────────────────────────────────┐
│                       MOTOR DE ANÁLISE                               │
│                                                                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐              │
│  │  Detecção de │  │  Motor de    │  │  Detector de │              │
│  │  Anomalias   │  │  Rightsizing │  │  Desperdícios│              │
│  │  (Prophet)   │  │  (CPU/Mem)   │  │  (Recursos   │              │
│  │              │  │              │  │  ociosos)    │              │
│  └──────────────┘  └──────────────┘  └──────────────┘              │
│  ┌──────────────┐  ┌──────────────┐                                 │
│  │  Otimizador  │  │  Motor de    │                                 │
│  │  RI/SP       │  │  Recomen-    │                                 │
│  │              │  │  dações      │                                 │
│  └──────────────┘  └──────────────┘                                 │
└────────────────────────────┬────────────────────────────────────────┘
                              │
┌────────────────────────────▼────────────────────────────────────────┐
│                           SAÍDAS                                     │
│                                                                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────────┐  │
│  │  Dashboards  │  │  Alertas     │  │  FastAPI REST            │  │
│  │  Grafana     │  │  Slack/Teams │  │  (dados + recomendações) │  │
│  └──────────────┘  └──────────────┘  └──────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  Relatórios Executivos PDF/HTML (revisão mensal de custos)   │   │
│  └──────────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Funcionalidades

| Funcionalidade | Descrição |
|----------------|-----------|
| Coleta multi-cloud | Azure Cost Management, AWS Cost Explorer, OCI Cost Reports |
| Detecção de anomalias | Previsão com Prophet detecta picos de gasto automaticamente |
| Rightsizing | Analisa utilização de CPU/memória para recomendar redução de VMs |
| Detecção de desperdício | Encontra discos soltos, LBs ociosos, VMs paradas, buckets vazios |
| Otimizador RI/SP | Recomenda compras de Reserved Instances e Savings Plans |
| Relatórios executivos | PDFs mensais com tendências, maiores gastos e economias obtidas |
| Alertas de budget | Limiares configuráveis por time/nuvem via Slack/Teams |
| API REST | Endpoints FastAPI para integração com outros sistemas |
| Dashboards Grafana | Painéis prontos de visão geral, breakdown e tendências de custo |

---

## Economia Potencial

Resultados típicos após 30 dias:

| Oportunidade | Economia Média |
|--------------|---------------|
| Rightsizing de VMs superprovisionadas | 15–25% |
| Remoção de recursos ociosos/soltos | 8–12% |
| Compra de Reserved Instances | 30–40% vs on-demand |
| Uso de Spot/preemptível | 60–80% vs on-demand |
| **Redução potencial total** | **25–40%** |

---

## Estrutura do Projeto

```
finops-cloud-optimizer/
├── src/
│   ├── collectors/
│   │   ├── aws_cost_collector.py      # Cost Explorer: RI, SP, anomalias, rightsizing
│   │   ├── azure_cost_collector.py    # Cost Management: orçamentos, advisor, tags
│   │   └── oci_cost_collector.py      # OCI Usage API: compartimentos, serviços
│   ├── analyzers/
│   │   ├── cost_anomaly_detector.py   # Z-Score + IQR + Prophet forecasting
│   │   └── waste_detector.py          # Azure (discos, IPs, VMs) + AWS (EBS, ALBs)
│   ├── recommendations/
│   │   └── recommendation_engine.py  # Score de prioridade, RI/SP, rightsizing
│   ├── reports/
│   │   └── cost_report_generator.py  # Relatório HTML executivo + PDF (weasyprint)
│   ├── notifications/
│   │   ├── slack_notifier.py          # Alertas ricos com Block Kit
│   │   └── teams_notifier.py          # Adaptive Cards para Microsoft Teams
│   └── api/
│       ├── main.py                    # FastAPI app, middleware, rotas
│       └── routers/                   # costs, recommendations, waste, anomalies
├── infrastructure/
│   ├── terraform/                     # Azure Container Apps + PostgreSQL + S3
│   └── docker/                        # Dockerfile multi-stage + docker-compose
├── config/
│   ├── budgets.yaml                   # Orçamentos multi-nuvem por time/serviço
│   ├── cost_allocation_tags.yaml      # Taxonomia de tags obrigatórias
│   └── policies/waste_thresholds.yaml # Limiares de detecção de desperdício
├── docs/
│   └── finops-framework.md           # Guia completo do framework FinOps
├── tests/unit/
│   ├── test_cost_anomaly_detector.py # 20+ testes unitários
│   └── test_waste_detector.py         # 25+ testes unitários
└── scripts/
    └── deploy.sh                      # Deploy: local | azure | kubernetes
```

---

## Início Rápido

```bash
# Clonar e configurar
git clone https://github.com/leandroninja/finops-cloud-optimizer
cp config/budgets.yaml.example config/budgets.yaml

# Definir credenciais
export AZURE_SUBSCRIPTION_ID="..."
export AZURE_TENANT_ID="..."
export AWS_ACCESS_KEY_ID="..."
export AWS_SECRET_ACCESS_KEY="..."
export OCI_TENANCY_OCID="..."

# Subir com Docker Compose
docker-compose -f infrastructure/docker/docker-compose.yml up -d

# Coletar custos
python -m src.collectors.azure_cost_collector
python -m src.collectors.aws_cost_collector

# Gerar recomendações
python -m src.recommendations.recommendation_engine

# Visualizar dashboards
# http://localhost:3000  → Grafana (admin/admin)
# http://localhost:8000/docs → FastAPI Swagger UI
```

---

## Autor

**Leandro Oliveira Moraes**  
Arquiteto Sênior DevOps & Multi-Cloud | Segurança & FinOps  
Intel Cloud FinOps Certified | Harness Cloud Cost Management  
[LinkedIn](https://linkedin.com/in/leandro-oliveira-26b14768)
