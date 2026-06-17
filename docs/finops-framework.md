# FinOps Framework — Implementation Guide

## Overview

This document describes the FinOps practices implemented in this platform, aligned with the **FinOps Foundation Framework** phases (Inform → Optimize → Operate) and the **Intel Cloud FinOps Certified** methodology.

---

## 1. Inform Phase

### 1.1 Cost Visibility

**Multi-cloud cost collection** runs every 6 hours, pulling data from:

| Cloud | API | Granularity | Dimensions |
|-------|-----|-------------|------------|
| AWS | Cost Explorer (`get_cost_and_usage`) | Daily | Service, Account, Region, Tag |
| Azure | Cost Management Query API | Daily | ResourceGroup, ServiceName, Location |
| OCI | Usage API (`request_summarized_usages`) | Daily | CompartmentId, Service |

All data is normalized into a unified schema and stored in PostgreSQL with a `Cloud` column for cross-cloud comparison.

### 1.2 Cost Allocation

Resources are tagged using the taxonomy defined in `config/cost_allocation_tags.yaml`:

```
Mandatory: Environment, Team, CostCenter, Project
Optional:  Owner, CreatedAt, ExpiresAt, DataClassification
```

**Chargeback vs. Showback:**
- **Showback**: Default mode — teams see their allocated costs in Grafana dashboards
- **Chargeback**: Enabled per team via `billing_mode: chargeback` in `config/budgets.yaml`

### 1.3 Budget Tracking

Budgets are defined at multiple levels:

```
L1: Cloud-level total (e.g., aws-monthly-total: $50,000)
L2: Service-level (e.g., aws-ec2-compute: $20,000)
L3: Team-level (e.g., team-devops-all-clouds: $15,000)
```

Alert thresholds trigger Slack/Teams notifications at 75%, 90%, and 100%.

### 1.4 Anomaly Detection

Two complementary detection methods:

**Statistical (Z-Score + IQR):**
- Computes Z-score for each daily cost point per service
- Flags points where `|z| > 2.5` OR cost falls outside `Q3 + 1.5*IQR`
- Severity: CRITICAL (>200% deviation) → HIGH (>100%) → MEDIUM (>50%) → LOW

**Prophet Forecasting:**
- Fits a time-series model with daily/weekly seasonality
- Flags when actual cost deviates >30% from 95% confidence interval
- Better at catching trend-based anomalies that Z-score misses

---

## 2. Optimize Phase

### 2.1 Waste Detection

Automated detection runs daily, covering:

| Waste Type | Cloud | Detection Method | Avg Savings |
|------------|-------|-----------------|-------------|
| Unattached EBS volumes | AWS | EC2 API status=available | $8-125/vol/mo |
| Idle Load Balancers | AWS | CloudWatch RequestCount=0 (7d) | $16/LB/mo |
| Unattached Managed Disks | Azure | Disk state=Unattached | $5-170/disk/mo |
| Unassociated Public IPs | Azure | ip_configuration=None | $3.65/IP/mo |
| Stopped VMs with Premium SSD | Azure | deallocated + Premium_LRS | $20-100+/mo |

Exemptions:
- Resources tagged `FinOpsExempt: true`
- DR resources matching pattern `dr-*`
- Resources with valid `ExpiresAt` tag

### 2.2 Rightsizing

EC2 rightsizing uses AWS Cost Explorer recommendations (`CROSS_INSTANCE_FAMILY`):

```
Selection criteria:
  - CPU avg < 40% over 14 days (cost-optimized)
  - Memory avg < 40% (requires CloudWatch agent)
  - Minimum $50/month estimated savings
```

The recommendation engine scores each opportunity by:
```
priority = (savings_score * effort_weight * risk_weight)

effort_weight: LOW=1.0, MEDIUM=0.7, HIGH=0.4
risk_weight:   LOW=1.0, MEDIUM=0.8, HIGH=0.5
```

### 2.3 Reserved Instance / Savings Plans Strategy

**Coverage targets:**
- Baseline EC2 (t3/m5/r5 families): 70% RI coverage (1-year convertible)
- RDS Multi-AZ: 60% RI coverage (1-year)
- EKS on-demand baseline: 40% Savings Plans coverage

**Decision framework:**
```
If workload is stable (>90% uptime, consistent sizing):
    → 1-year Convertible RI (all upfront for max savings)
If workload varies but predictable baseline:
    → Compute Savings Plans (flexible across instance families)
If workload is bursty/experimental:
    → On-demand + Spot where possible
```

**Azure Reserved Instances:**
- Azure VMs (3-year): ~40% discount vs pay-as-you-go
- Azure SQL (1-year): ~30% discount
- AKS system node pools (1-year): ~35% discount

### 2.4 Spot / Preemptible Usage

| Workload Type | Spot Eligible | Interruption Tolerance |
|---------------|---------------|------------------------|
| Batch ETL jobs | ✅ Yes | High — restart from checkpoint |
| ML training | ✅ Yes | High — MLflow checkpointing |
| Development environments | ✅ Yes | High — stateless |
| Production API servers | ❌ No | Zero — use on-demand |
| Stateful databases | ❌ No | Zero |

EKS uses **Karpenter** with mixed provisioner:
- System workloads: ON_DEMAND
- Batch/ML: SPOT (with fallback to ON_DEMAND via `karpenter.sh/capacity-type`)

---

## 3. Operate Phase

### 3.1 FinOps Workflows

**Daily:**
- 06:00 UTC: Waste detection scan
- 06:30 UTC: Budget utilization check + alerts
- 07:00 UTC: Anomaly detection against prior 30-day baseline

**Weekly (Monday 08:00 UTC):**
- Weekly digest to Slack `#finops-alerts` and Teams
- Top 10 recommendations updated

**Monthly (1st business day):**
- Full executive HTML + PDF report generated
- Savings achieved vs. prior month tracked
- RI/SP utilization review

### 3.2 KPIs and SLOs

| KPI | Target | Alert Threshold |
|-----|--------|-----------------|
| Cloud spend growth MoM | ≤5% | >10% |
| Waste as % of total spend | <5% | >10% |
| RI/SP coverage (compute) | >70% | <50% |
| Rightsizing adoption rate | >60% of recs implemented | <30% |
| Anomaly detection SLA | Alert within 24h of spike | >24h |
| Budget overage incidents | 0 per month | Any |

### 3.3 Governance

**Tagging compliance:**
- Daily scan reports untagged resources
- Violations sent to `#finops-compliance`
- Resources without mandatory tags after 7 days → flagged for deletion review

**Cost review cadence:**
```
Weekly: Engineering leads review team spend
Monthly: CTO review — total cloud costs, savings achieved, roadmap
Quarterly: FinOps team — RI/SP renewal decisions, architecture efficiency review
Annual: Cloud vendor contract negotiations (EDP/PPA)
```

### 3.4 Automation Guardrails

All auto-remediation requires human approval except:
- Creating disk snapshots before deletion
- Sending budget alerts
- Generating reports

Actions requiring approval gate:
- Deleting unattached disks (7-day waiting period)
- Stopping idle VMs
- Changing instance types

---

## 4. Reference Architecture

```
                     ┌──────────────────────────────┐
                     │      FinOps Platform          │
                     │                              │
  AWS Cost Explorer ─┤  Collectors (every 6h)       │
  Azure Cost Mgmt  ─┤  → PostgreSQL (30d retention) │
  OCI Usage API    ─┤                              │
                     │  Analyzers (daily)            │
                     │  ├─ Waste Detector             │
                     │  ├─ Anomaly Detector           │
                     │  └─ Recommendation Engine     │
                     │                              │
                     │  Outputs                     │
                     │  ├─ FastAPI REST (:8000)      │
                     │  ├─ Grafana Dashboards (:3000)│
                     │  ├─ Slack / Teams Alerts      │
                     │  └─ Monthly PDF Reports       │
                     └──────────────────────────────┘
```

---

## 5. Typical Savings Timeline

| Month | Action | Expected Savings |
|-------|--------|-----------------|
| 1 | Remove unattached disks + idle IPs | 8-12% |
| 1-2 | Delete idle load balancers | 3-5% |
| 2-3 | Rightsize top 20 over-provisioned VMs | 10-15% |
| 3 | Purchase 1-year RIs for stable workloads | 15-25% |
| 3-6 | Expand Spot usage for batch/ML | 5-10% |
| **Ongoing** | **Total potential reduction** | **25-40%** |

---

## Author

**Leandro Oliveira Moraes**  
Senior DevOps & Multi-Cloud Architect | FinOps Certified (Intel Cloud FinOps, Harness CCM)  
[LinkedIn](https://linkedin.com/in/leandro-oliveira-26b14768)
