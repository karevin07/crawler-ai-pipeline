import pytest
from pydantic import ValidationError

from crawler_ai.schemas import EnrichmentUpsertRequest


class TestEnrichmentUpsertRequest:
    def test_rejects_all_empty(self):
        with pytest.raises(ValidationError):
            EnrichmentUpsertRequest()

    def test_rejects_model_only(self):
        # `model` alone is just metadata, not real enrichment content.
        with pytest.raises(ValidationError):
            EnrichmentUpsertRequest(model="gpt-4o-mini")

    def test_rejects_blank_summary(self):
        with pytest.raises(ValidationError):
            EnrichmentUpsertRequest(summary="   ")

    def test_accepts_summary(self):
        assert EnrichmentUpsertRequest(summary="a real summary").summary == "a real summary"

    def test_accepts_zero_importance_score(self):
        # 0 is a valid score, not "empty".
        assert EnrichmentUpsertRequest(importance_score=0).importance_score == 0

    def test_accepts_topics_only(self):
        assert EnrichmentUpsertRequest(topics=["ai"]).topics == ["ai"]
