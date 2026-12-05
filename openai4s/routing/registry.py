"""Model and expert catalogs used by the three routing gates."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from typing import Any, Mapping

DEFAULT_MODEL = "k3"
TEXT_MODEL = "deepseek/deepseek-v4.1-flash"
IMAGE_MODEL = "azure/mai-image-2.7-flash"
EMBEDDING_MODEL = "baai/bge-m3"
RERANK_MODEL = "ali/qwen3-reranker-8b"
DECISION_MODEL = "azure/decision-1.1"
MAIN_AGENT = "main-agent"
MODEL_OVERRIDES_SETTING = "routing.model_profiles"
ROUTING_CONFIG_SETTING = "routing.planner_config"


@dataclass(frozen=True)
class ModelProfile:
    id: str
    provider: str
    description: str
    strengths: tuple[str, ...]
    category: str = "text"
    available: bool = True
    discovered_env_names: tuple[str, ...] = ()
    cost_weight: float = 1.0
    latency_weight: float = 1.0
    quality_prior: float = 0.5
    capabilities: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "description": self.description,
            "strengths": list(self.strengths),
            "category": self.category,
            "available": self.available,
            "discovered_env_names": list(self.discovered_env_names),
            "cost_weight": self.cost_weight,
            "latency_weight": self.latency_weight,
            "quality_prior": self.quality_prior,
            "capabilities": list(self.capabilities or self.default_capabilities()),
        }

    def default_capabilities(self) -> tuple[str, ...]:
        if self.category == "text":
            return ("text_generation", "code", "planner")
        return (self.category,)


@dataclass(frozen=True)
class ExpertProfile:
    id: str
    model_id: str
    skill_names: tuple[str, ...]
    description: str
    capabilities: frozenset[str]
    supporting_model_ids: tuple[str, ...] = ()
    system_prompt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "model_id": self.model_id,
            "skill_names": list(self.skill_names),
            "description": self.description,
            "capabilities": sorted(self.capabilities),
            "supporting_model_ids": list(self.supporting_model_ids),
        }


CATEGORY_EXPERTS = {
    "data_analysis": "cohort-analyst",
    "visualization": "viz-expert",
    "writing": "paper-writer",
    "literature": "evidence-retriever",
    "vision": "vision-expert",
    "coding": MAIN_AGENT,
}
CATEGORIES = frozenset(CATEGORY_EXPERTS)
COMMON_SKILLS = frozenset(
    {
        "figure-composer",
        "figure-style",
        "literature-review",
        "paper-narrative",
        "text-features",
    }
)

_BUILTIN_MODELS = (
    ModelProfile(
        DEFAULT_MODEL,
        "default",
        "Default orchestration model for long-running work, coding, and data analysis.",
        ("general orchestration", "long tasks", "coding", "data analysis"),
    ),
    ModelProfile(
        TEXT_MODEL,
        "deepseek",
        "通用文本模型，擅长快速数据分析、统计汇总、代码与 IMRaD 写作。",
        ("快速分析", "写作", "代码", "IMRaD"),
        available=True,
    ),
    ModelProfile(
        DECISION_MODEL,
        "azure",
        "决策推理模型，擅长任务分类、路由判断、复杂分析与研究规划。",
        ("任务分类", "路由判断", "复杂分析", "研究规划"),
        available=True,
    ),
    ModelProfile(
        IMAGE_MODEL,
        "azure",
        "图像多模态模型，擅长图表理解、影像描述、图表生成与可视化解释。",
        ("图表理解", "影像描述", "可视化", "多模态"),
        category="image",
        available=True,
    ),
    ModelProfile(
        EMBEDDING_MODEL,
        "baai",
        "向量嵌入模型，擅长语义检索、相似病例与文献召回。",
        ("语义检索", "相似病例", "文献召回"),
        category="embedding",
        available=True,
    ),
    ModelProfile(
        RERANK_MODEL,
        "ali",
        "重排模型，擅长文献与证据排序、检索结果精排。",
        ("证据排序", "文献精排"),
        category="rerank",
        available=True,
    ),
)

_BUILTIN_EXPERTS = (
    ExpertProfile(
        "cohort-analyst",
        DEFAULT_MODEL,
        ("tcm-cohort-builder", "tcm-his-schema"),
        "Builds clinical cohorts, applies inclusion/exclusion criteria, and reports CONSORT flow.",
        frozenset({"data_analysis"}),
    ),
    ExpertProfile(
        "viz-expert",
        IMAGE_MODEL,
        ("figure-composer", "tcm-prescription-mining"),
        "Creates statistical charts and research visualizations.",
        frozenset({"visualization"}),
    ),
    ExpertProfile(
        "evidence-steward",
        DEFAULT_MODEL,
        ("evidence-constrained-writing",),
        "Builds the analysis manifest and evidence-bound claim ledger without introducing new analysis.",
        frozenset({"evidence"}),
    ),
    ExpertProfile(
        "paper-writer",
        TEXT_MODEL,
        ("evidence-constrained-writing",),
        "Writes IMRaD manuscripts only from evidence-bound claims and exact Artifact versions.",
        frozenset({"writing"}),
    ),
    ExpertProfile(
        "result-synthesizer",
        DECISION_MODEL,
        (),
        "Fuses dependency artifacts, reconciles disagreements, and traces conclusions to exact evidence versions.",
        frozenset({"synthesis"}),
    ),
    ExpertProfile(
        "logic-validator",
        DECISION_MODEL,
        ("evidence-constrained-writing",),
        "Checks manuscript claims against source artifacts and deterministic evidence checks.",
        frozenset({"validation"}),
    ),
    ExpertProfile(
        "evidence-retriever",
        EMBEDDING_MODEL,
        ("literature-review", "tcm-graph-queries"),
        "Retrieves literature and evidence, then reranks the candidates.",
        frozenset({"literature"}),
        (RERANK_MODEL,),
    ),
    ExpertProfile(
        "vision-expert",
        IMAGE_MODEL,
        ("figure-composer",),
        "Understands images and drafts imaging reports.",
        frozenset({"vision"}),
    ),
)

_ENV_CATEGORY_TOKENS = {
    "embedding": ("EMBEDDING", "VECTOR"),
    "rerank": ("RERANK", "RERANKER"),
    "image": ("IMAGE", "VISION", "VISUAL", "MULTIMODAL"),
    "text": ("TEXT", "CHAT", "LLM", "GENERAL"),
}
_CATEGORY_MODEL_IDS = {
    "text": TEXT_MODEL,
    "image": IMAGE_MODEL,
    "embedding": EMBEDDING_MODEL,
    "rerank": RERANK_MODEL,
}
_REGISTERED_MODELS: dict[str, ModelProfile] = {}


def discover_shengsuanyun_models(
    environ: Mapping[str, str] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Infer model categories from environment variable NAMES only.

    Values are deliberately never accessed. The returned ids are category
    placeholders until an operator registers the exact provider model id.
    """

    source = os.environ if environ is None else environ
    discovered: dict[str, list[str]] = {}
    for name in source:
        upper = str(name).upper()
        if not upper.startswith("SHENGSUANYUN_"):
            continue
        for category, tokens in _ENV_CATEGORY_TOKENS.items():
            if any(token in upper for token in tokens):
                discovered.setdefault(category, []).append(str(name))
    return {
        _CATEGORY_MODEL_IDS[category]: tuple(sorted(names))
        for category, names in discovered.items()
    }


def _settings_overrides(settings: Any) -> dict[str, dict[str, Any]]:
    if settings is None:
        return {}
    raw: Any = settings
    if not isinstance(settings, Mapping):
        getter = getattr(settings, "get_setting", None)
        if not callable(getter):
            return {}
        raw = getter(MODEL_OVERRIDES_SETTING, "{}")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    if isinstance(raw, list):
        raw = {
            str(item.get("id")): item
            for item in raw
            if isinstance(item, Mapping) and item.get("id")
        }
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(model_id): dict(value)
        for model_id, value in raw.items()
        if isinstance(value, Mapping)
    }


class RoutingRegistry:
    def __init__(
        self,
        *,
        settings: Any = None,
        environ: Mapping[str, str] | None = None,
        model_profiles: list[Mapping[str, Any]] | None = None,
        specialists: list[Mapping[str, Any]] | None = None,
        skills: list[Mapping[str, Any]] | None = None,
    ) -> None:
        discovered = discover_shengsuanyun_models(environ)
        overrides = _settings_overrides(settings)
        raw_config: Any = {}
        getter = getattr(settings, "get_setting", None)
        if callable(getter):
            raw_config = getter(ROUTING_CONFIG_SETTING, "{}")
        if isinstance(raw_config, str):
            try:
                raw_config = json.loads(raw_config)
            except (TypeError, ValueError):
                raw_config = {}
        self.config = dict(raw_config) if isinstance(raw_config, Mapping) else {}
        for model_id, configured in (self.config.get("models") or {}).items():
            if isinstance(configured, Mapping):
                overrides[str(model_id)] = {
                    **overrides.get(str(model_id), {}),
                    **dict(configured),
                }
        self._models: dict[str, ModelProfile] = {}
        self._registered_ids = set(_REGISTERED_MODELS)
        for profile in model_profiles or []:
            if profile.get("deleted_at") or not profile.get("id"):
                continue
            model_id = str(profile["id"])
            overrides.setdefault(
                model_id,
                {
                    "provider": str(profile.get("provider") or "default"),
                    "description": str(
                        profile.get("name") or profile.get("model") or model_id
                    ),
                },
            )
            self._models[model_id] = ModelProfile(
                model_id,
                str(profile.get("provider") or "default"),
                str(profile.get("name") or profile.get("model") or model_id),
                (),
            )
        for builtin in (
            *self._models.values(),
            *_BUILTIN_MODELS,
            *_REGISTERED_MODELS.values(),
        ):
            env_names = discovered.get(builtin.id, ())
            profile = replace(
                builtin,
                available=builtin.available or bool(env_names),
                discovered_env_names=env_names,
            )
            override = overrides.get(profile.id, {})
            allowed = {
                key: override[key]
                for key in ("provider", "description", "strengths", "category")
                if key in override
            }
            if "strengths" in allowed:
                allowed["strengths"] = tuple(str(item) for item in allowed["strengths"])
            for key in ("cost_weight", "latency_weight", "quality_prior"):
                if key in override:
                    allowed[key] = float(override[key])
            if "capabilities" in override:
                allowed["capabilities"] = tuple(
                    str(item) for item in override.get("capabilities") or ()
                )
            self._models[profile.id] = replace(profile, **allowed)
        self._dynamic_skills = skills is not None
        self._skills = (
            {
                str(item.get("name")): dict(item)
                for item in skills
                if item.get("name") and item.get("enabled") is not False
            }
            if skills is not None
            else {}
        )
        self._experts = {profile.id: profile for profile in _BUILTIN_EXPERTS}
        for specialist in specialists or []:
            if specialist.get("enabled") is False or not specialist.get("name"):
                continue
            expert_id = str(specialist["name"])
            configured = (self.config.get("experts") or {}).get(expert_id) or {}
            self._experts[expert_id] = ExpertProfile(
                expert_id,
                str(configured.get("model_id") or DEFAULT_MODEL),
                tuple(
                    str(item)
                    for item in configured.get(
                        "skill_names", specialist.get("skill_names") or ()
                    )
                ),
                str(specialist.get("description") or expert_id),
                frozenset(
                    str(item)
                    for item in configured.get(
                        "capabilities",
                        specialist.get("capabilities") or ("explanation",),
                    )
                ),
                system_prompt=str(specialist.get("system_prompt") or ""),
            )
        for expert_id, configured in (self.config.get("experts") or {}).items():
            if expert_id not in self._experts or not isinstance(configured, Mapping):
                continue
            current = self._experts[expert_id]
            self._experts[expert_id] = replace(
                current,
                model_id=str(configured.get("model_id") or current.model_id),
                skill_names=tuple(
                    str(item)
                    for item in configured.get("skill_names", current.skill_names)
                ),
                capabilities=frozenset(
                    str(item)
                    for item in configured.get("capabilities", current.capabilities)
                ),
            )

    def list_models(self) -> list[ModelProfile]:
        return list(self._models.values())

    def list_experts(self) -> list[ExpertProfile]:
        return list(self._experts.values())

    def get_model(self, model_id: str) -> ModelProfile | None:
        return self._models.get(model_id)

    def get_expert(self, expert_id: str) -> ExpertProfile | None:
        return self._experts.get(expert_id)

    def resolve_model_id(self, model_id: str) -> str:
        if (
            model_id in self._registered_ids
            or model_id not in _CATEGORY_MODEL_IDS.values()
        ):
            return model_id
        category = next(
            key for key, value in _CATEGORY_MODEL_IDS.items() if value == model_id
        )
        registered = [
            profile.id
            for profile in self._models.values()
            if profile.id in self._registered_ids
            and profile.category == category
            and profile.provider.casefold() == "shengsuanyun"
        ]
        return registered[-1] if registered else model_id

    def experts_for_category(self, category: str) -> list[ExpertProfile]:
        return [
            profile
            for profile in self._experts.values()
            if category in profile.capabilities
        ]

    def register_model(
        self, profile: ModelProfile | None = None, **kwargs: Any
    ) -> ModelProfile:
        if profile is None:
            if "strengths" in kwargs:
                kwargs["strengths"] = tuple(kwargs["strengths"])
            profile = ModelProfile(**kwargs)
        if not profile.id.strip():
            raise ValueError("model id is required")
        self._models[profile.id] = profile
        self._registered_ids.add(profile.id)
        return profile

    def has_skill(self, name: str) -> bool:
        return name in self._skills if self._dynamic_skills else True

    def catalog(self) -> dict[str, Any]:
        experts = [profile.to_dict() for profile in self.list_experts()]
        return {
            "default_model": DEFAULT_MODEL,
            "models": [profile.to_dict() for profile in self.list_models()],
            "experts": experts,
            "specialists": experts,
            "skills": list(self._skills.values()),
            "category_experts": dict(CATEGORY_EXPERTS),
            "planner_config": self.config,
        }


def validate_planner_config(
    registry: RoutingRegistry, value: Mapping[str, Any]
) -> dict[str, Any]:
    models = value.get("models") or {}
    experts = value.get("experts") or {}
    if not isinstance(models, Mapping) or not isinstance(experts, Mapping):
        raise ValueError("planner config models and experts must be objects")
    allowed_capabilities = {
        "text_generation",
        "code",
        "planner",
        "vision",
        "image_generation",
        "embedding",
        "rerank",
    }
    clean_models = {}
    for model_id, raw in models.items():
        if registry.get_model(str(model_id)) is None or not isinstance(raw, Mapping):
            raise ValueError(f"unknown model or invalid model config: {model_id}")
        capabilities = tuple(str(item) for item in raw.get("capabilities") or ())
        if not capabilities or any(
            item not in allowed_capabilities for item in capabilities
        ):
            raise ValueError(f"invalid model capabilities: {model_id}")
        clean_models[str(model_id)] = {"capabilities": list(capabilities)}
    clean_experts = {}
    for expert_id, raw in experts.items():
        profile = registry.get_expert(str(expert_id))
        if profile is None or not isinstance(raw, Mapping):
            raise ValueError(f"unknown expert or invalid expert config: {expert_id}")
        model_id = str(raw.get("model_id") or profile.model_id)
        if registry.get_model(model_id) is None:
            raise ValueError(f"unknown expert model: {model_id}")
        names = tuple(str(item) for item in raw.get("skill_names") or ())
        if any(not registry.has_skill(name) for name in names):
            raise ValueError(f"unknown or disabled Skill for {expert_id}")
        clean_experts[str(expert_id)] = {
            "model_id": model_id,
            "skill_names": list(names),
            "capabilities": sorted(
                str(item) for item in raw.get("capabilities", profile.capabilities)
            ),
        }
    return {"models": clean_models, "experts": clean_experts}


def register_model(profile: ModelProfile | None = None, **kwargs: Any) -> ModelProfile:
    """Register an exact model id for subsequently constructed registries."""

    if profile is None:
        if "strengths" in kwargs:
            kwargs["strengths"] = tuple(kwargs["strengths"])
        profile = ModelProfile(**kwargs)
    if not profile.id.strip():
        raise ValueError("model id is required")
    _REGISTERED_MODELS[profile.id] = profile
    return profile


__all__ = [
    "CATEGORIES",
    "CATEGORY_EXPERTS",
    "COMMON_SKILLS",
    "DEFAULT_MODEL",
    "EMBEDDING_MODEL",
    "ExpertProfile",
    "IMAGE_MODEL",
    "MAIN_AGENT",
    "MODEL_OVERRIDES_SETTING",
    "ModelProfile",
    "RERANK_MODEL",
    "ROUTING_CONFIG_SETTING",
    "RoutingRegistry",
    "TEXT_MODEL",
    "validate_planner_config",
    "discover_shengsuanyun_models",
    "register_model",
]
