from __future__ import annotations

from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.registry import (
    EMBEDDING_MODEL,
    IMAGE_MODEL,
    RERANK_MODEL,
    TEXT_MODEL,
    ModelProfile,
    RoutingRegistry,
    discover_shengsuanyun_models,
)


def test_builtin_catalog_is_complete_and_expert_skills_are_scoped():
    registry = RoutingRegistry(environ={})

    assert {profile.id for profile in registry.list_models()} >= {
        "k3",
        TEXT_MODEL,
        IMAGE_MODEL,
        EMBEDDING_MODEL,
        RERANK_MODEL,
    }
    experts = {profile.id: profile for profile in registry.list_experts()}
    assert set(experts) == {
        "cohort-analyst",
        "evidence-steward",
        "viz-expert",
        "paper-writer",
        "result-synthesizer",
        "logic-validator",
        "evidence-retriever",
        "vision-expert",
    }
    assert experts["cohort-analyst"].model_id == "k3"
    assert experts["cohort-analyst"].skill_names == (
        "tcm-cohort-builder",
        "tcm-his-schema",
    )
    assert experts["viz-expert"].model_id == IMAGE_MODEL
    assert experts["paper-writer"].skill_names == ("evidence-constrained-writing",)
    assert experts["evidence-retriever"].model_id == EMBEDDING_MODEL
    assert experts["evidence-retriever"].supporting_model_ids == (RERANK_MODEL,)
    assert experts["vision-expert"].model_id == IMAGE_MODEL
    for profile in registry.list_models():
        assert profile.description
        assert profile.strengths


def test_model_descriptions_can_be_overridden_and_exact_ids_registered():
    registry = RoutingRegistry(
        settings={
            "k3": {
                "description": "Local k3 override",
                "strengths": ["private orchestration"],
            }
        },
        environ={},
    )
    registry.register_model(
        ModelProfile(
            "shengsuanyun-qwen3-text",
            "Shengsuanyun",
            "Precisely registered text deployment",
            ("writing",),
        )
    )

    assert registry.get_model("k3").description == "Local k3 override"
    assert registry.get_model("k3").strengths == ("private orchestration",)
    assert registry.get_model("shengsuanyun-qwen3-text").available is True
    plan = RoutingClassifier(registry).classify("Write an IMRaD manuscript")
    assert plan.model == "shengsuanyun-qwen3-text"


class _NamesOnly(dict):
    def __getitem__(self, key):
        raise AssertionError("environment values must not be read")

    def items(self):
        raise AssertionError("environment values must not be read")

    def values(self):
        raise AssertionError("environment values must not be read")


def test_shengsuanyun_discovery_uses_only_names_and_category_placeholders():
    environ = _NamesOnly(
        {
            "Shengsuanyun_TEXT_MODEL": "secret-text-value",
            "SHENGSUANYUN_VISION_ENDPOINT": "secret-image-value",
            "Shengsuanyun_EMBEDDING_MODEL": "secret-embedding-value",
            "Shengsuanyun_RERANK_MODEL": "secret-rerank-value",
            "Shengsuanyun_API_KEY": "must-not-leak",
        }
    )

    discovered = discover_shengsuanyun_models(environ)
    registry = RoutingRegistry(environ=environ)
    public = registry.catalog()

    assert set(discovered) == {TEXT_MODEL, IMAGE_MODEL, EMBEDDING_MODEL, RERANK_MODEL}
    assert registry.get_model(TEXT_MODEL).available is True
    assert registry.get_model(IMAGE_MODEL).available is True
    assert registry.get_model(EMBEDDING_MODEL).available is True
    assert registry.get_model(RERANK_MODEL).available is True
    assert "must-not-leak" not in str(public)
    assert "secret-text-value" not in str(public)
