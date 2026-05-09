#!/usr/bin/env bash
# FinOps Cloud Optimizer — deployment script
# Supports: local (docker-compose), azure (Container Apps), kubernetes

set -euo pipefail

# ── Config ────────────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
IMAGE_NAME="${IMAGE_NAME:-finops-api}"
IMAGE_TAG="${IMAGE_TAG:-$(git -C "${PROJECT_ROOT}" rev-parse --short HEAD 2>/dev/null || echo 'latest')}"
REGISTRY="${CONTAINER_REGISTRY:-}"
ENVIRONMENT="${ENVIRONMENT:-dev}"
DEPLOY_TARGET="${1:-local}"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RESET='\033[0m'

log()    { echo -e "${CYAN}[$(date +%H:%M:%S)] $*${RESET}"; }
success(){ echo -e "${GREEN}✓ $*${RESET}"; }
warn()   { echo -e "${YELLOW}⚠ $*${RESET}"; }
error()  { echo -e "${RED}✗ $*${RESET}" >&2; exit 1; }

# ── Validate environment vars ─────────────────────────────────────────────────
validate_env() {
    local required_vars=()
    case "${DEPLOY_TARGET}" in
      azure)
        required_vars=(AZURE_SUBSCRIPTION_ID AZURE_TENANT_ID CONTAINER_REGISTRY)
        ;;
      kubernetes)
        required_vars=(KUBECONFIG CONTAINER_REGISTRY)
        ;;
      local)
        ;;
    esac

    for var in "${required_vars[@]}"; do
        [[ -z "${!var:-}" ]] && error "Required env var ${var} is not set"
    done
    success "Environment validation passed"
}

# ── Build Docker image ─────────────────────────────────────────────────────────
build_image() {
    log "Building Docker image: ${IMAGE_NAME}:${IMAGE_TAG}"
    docker build \
        -f "${PROJECT_ROOT}/infrastructure/docker/Dockerfile" \
        -t "${IMAGE_NAME}:${IMAGE_TAG}" \
        -t "${IMAGE_NAME}:latest" \
        --build-arg BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        --build-arg GIT_COMMIT="${IMAGE_TAG}" \
        "${PROJECT_ROOT}"
    success "Image built: ${IMAGE_NAME}:${IMAGE_TAG}"
}

# ── Security scan ─────────────────────────────────────────────────────────────
scan_image() {
    log "Running Trivy security scan..."
    if command -v trivy &>/dev/null; then
        trivy image \
            --exit-code 1 \
            --severity HIGH,CRITICAL \
            --ignore-unfixed \
            "${IMAGE_NAME}:${IMAGE_TAG}" || {
            warn "Trivy found vulnerabilities — review before deploying to prod"
            [[ "${ENVIRONMENT}" == "prod" ]] && error "Blocking prod deploy due to HIGH/CRITICAL CVEs"
        }
        success "Security scan complete"
    else
        warn "Trivy not installed — skipping image security scan"
    fi
}

# ── Push image ────────────────────────────────────────────────────────────────
push_image() {
    [[ -z "${REGISTRY}" ]] && { warn "No registry set — skipping push"; return; }
    local full_tag="${REGISTRY}/${IMAGE_NAME}:${IMAGE_TAG}"
    local latest_tag="${REGISTRY}/${IMAGE_NAME}:latest"

    log "Tagging and pushing: ${full_tag}"
    docker tag "${IMAGE_NAME}:${IMAGE_TAG}" "${full_tag}"
    docker tag "${IMAGE_NAME}:${IMAGE_TAG}" "${latest_tag}"
    docker push "${full_tag}"
    docker push "${latest_tag}"
    success "Image pushed: ${full_tag}"
}

# ── Deploy: local docker-compose ──────────────────────────────────────────────
deploy_local() {
    log "Deploying locally with docker-compose..."
    cd "${PROJECT_ROOT}/infrastructure/docker"

    docker-compose pull --ignore-pull-failures 2>/dev/null || true
    docker-compose up -d --build --remove-orphans

    log "Waiting for API to become healthy..."
    local retries=0
    until curl -sf http://localhost:8000/health >/dev/null 2>&1; do
        ((retries++))
        [[ ${retries} -gt 30 ]] && error "API did not become healthy within 60s"
        sleep 2
    done

    success "Local deployment complete"
    echo ""
    echo "  API:     http://localhost:8000"
    echo "  Docs:    http://localhost:8000/docs"
    echo "  Grafana: http://localhost:3000  (admin/admin)"
}

# ── Deploy: Azure Container Apps ──────────────────────────────────────────────
deploy_azure() {
    log "Deploying to Azure Container Apps (${ENVIRONMENT})..."
    command -v az &>/dev/null || error "Azure CLI not installed"

    az account set --subscription "${AZURE_SUBSCRIPTION_ID}"

    local rg="rg-finops-${ENVIRONMENT}"
    local app_name="ca-finops-api-${ENVIRONMENT}"
    local full_image="${REGISTRY}/${IMAGE_NAME}:${IMAGE_TAG}"

    log "Updating container app: ${app_name}"
    az containerapp update \
        --name "${app_name}" \
        --resource-group "${rg}" \
        --image "${full_image}" \
        --output none

    log "Waiting for revision to be active..."
    az containerapp revision list \
        --name "${app_name}" \
        --resource-group "${rg}" \
        --query "[0].properties.runningState" \
        --output tsv

    local url
    url=$(az containerapp show \
        --name "${app_name}" \
        --resource-group "${rg}" \
        --query "properties.configuration.ingress.fqdn" \
        --output tsv)

    success "Azure deployment complete"
    echo ""
    echo "  URL:  https://${url}"
    echo "  Docs: https://${url}/docs"
}

# ── Deploy: Kubernetes ────────────────────────────────────────────────────────
deploy_kubernetes() {
    log "Deploying to Kubernetes (${ENVIRONMENT})..."
    command -v kubectl &>/dev/null || error "kubectl not installed"
    command -v helm &>/dev/null   || error "helm not installed"

    local namespace="finops-${ENVIRONMENT}"
    kubectl get namespace "${namespace}" &>/dev/null || kubectl create namespace "${namespace}"

    helm upgrade --install finops-optimizer \
        "${PROJECT_ROOT}/infrastructure/helm" \
        --namespace "${namespace}" \
        --set image.repository="${REGISTRY}/${IMAGE_NAME}" \
        --set image.tag="${IMAGE_TAG}" \
        --set environment="${ENVIRONMENT}" \
        --wait \
        --timeout 5m

    kubectl rollout status deployment/finops-api -n "${namespace}" --timeout=120s
    success "Kubernetes deployment complete"
}

# ── Run migrations ────────────────────────────────────────────────────────────
run_migrations() {
    log "Running database migrations..."
    if [[ -f "${PROJECT_ROOT}/scripts/migrate.py" ]]; then
        python "${PROJECT_ROOT}/scripts/migrate.py"
        success "Migrations complete"
    else
        warn "No migration script found — skipping"
    fi
}

# ── Smoke test ────────────────────────────────────────────────────────────────
smoke_test() {
    local base_url="${1:-http://localhost:8000}"
    log "Running smoke tests against ${base_url}..."

    local endpoints=("/health" "/" "/api/v1/waste/summary" "/api/v1/recommendations/summary")
    local failed=0

    for ep in "${endpoints[@]}"; do
        local status
        status=$(curl -sf -o /dev/null -w "%{http_code}" "${base_url}${ep}" 2>/dev/null || echo "000")
        if [[ "${status}" =~ ^2 ]]; then
            success "  GET ${ep} → ${status}"
        else
            warn "  GET ${ep} → ${status} (unexpected)"
            ((failed++))
        fi
    done

    [[ ${failed} -gt 0 ]] && error "Smoke tests failed (${failed} endpoint(s))"
    success "All smoke tests passed"
}

# ── Main ──────────────────────────────────────────────────────────────────────
main() {
    echo ""
    log "FinOps Cloud Optimizer — Deploy"
    log "Target: ${DEPLOY_TARGET} | Environment: ${ENVIRONMENT} | Tag: ${IMAGE_TAG}"
    echo ""

    validate_env
    build_image
    scan_image

    case "${DEPLOY_TARGET}" in
      local)
        deploy_local
        smoke_test "http://localhost:8000"
        ;;
      azure)
        push_image
        run_migrations
        deploy_azure
        ;;
      kubernetes|k8s)
        push_image
        run_migrations
        deploy_kubernetes
        ;;
      build-only)
        success "Build complete (deploy skipped)"
        ;;
      *)
        error "Unknown target: ${DEPLOY_TARGET}. Use: local | azure | kubernetes | build-only"
        ;;
    esac

    echo ""
    success "Deployment finished successfully!"
}

main "$@"
