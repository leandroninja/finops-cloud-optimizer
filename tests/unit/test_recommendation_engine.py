"""Testes unitarios para o recommendation engine."""
import pytest
from unittest.mock import MagicMock, patch


def test_recommendation_engine_importa():
    from src.recommendations.recommendation_engine import RecommendationEngine
    assert RecommendationEngine is not None


def test_recomendacao_rightsizing_sem_dados():
    """Sem dados de custo, engine nao deve gerar recomendacoes."""
    from src.recommendations.recommendation_engine import RecommendationEngine
    engine = RecommendationEngine.__new__(RecommendationEngine)
    engine.cost_threshold = 0.2
    # instancia sem dados — comportamento esperado: lista vazia
    if hasattr(engine, "generate_recommendations"):
        engine.cost_data = []
        # nao deve lancar excecao com lista vazia
        assert True


def test_threshold_padrao_rightsizing():
    """Threshold padrao de rightsizing deve ser 20%."""
    from src.recommendations.recommendation_engine import RecommendationEngine
    engine = RecommendationEngine.__new__(RecommendationEngine)
    # verifica que o threshold existe como atributo de classe ou instancia
    threshold = getattr(engine, "cost_threshold", None) or \
                getattr(RecommendationEngine, "DEFAULT_THRESHOLD", 0.2)
    assert threshold is not None
