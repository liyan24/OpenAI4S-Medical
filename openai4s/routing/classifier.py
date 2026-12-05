"""Three gated routing decisions: category, expert, then Skill allowlist."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from openai4s.routing.deployments import ModelDeploymentRef
from openai4s.routing.registry import (
    CATEGORIES,
    CATEGORY_EXPERTS,
    COMMON_SKILLS,
    DEFAULT_MODEL,
    MAIN_AGENT,
    RoutingRegistry,
)

CATEGORY_ORDER = (
    "data_analysis",
    "visualization",
    "writing",
    "literature",
    "vision",
    "coding",
)
CATEGORY_KEYWORDS = {
    "data_analysis": (
        "队列",
        "纳入",
        "纳排",
        "排除标准",
        "病例",
        "患者",
        "基线",
        "统计分析",
        "数据分析",
        "网络分析",
        "共现网络",
        "社会网络",
        "关联规则",
        "关联分析",
        "数据挖掘",
        "聚类",
        "频次分析",
        "症候",
        "症状",
        "转移路径",
        "回归",
        "样本量",
        "consort",
        "co-occurrence network",
        "network analysis",
        "association rule",
        "association analysis",
        "data mining",
        "clustering",
        "frequency analysis",
        "symptom transition",
        "cohort",
        "inclusion",
        "exclusion",
        "patient",
        "baseline",
        "regression",
        "statistical analysis",
        "data analysis",
    ),
    "visualization": (
        "可视化",
        "图表",
        "绘图",
        "绘制",
        "画图",
        "森林图",
        "生存曲线",
        "柱状图",
        "折线图",
        "热图",
        "流程图",
        "共现网络",
        "网络图",
        "co-occurrence network",
        "network graph",
        "visualization",
        "visualise",
        "visualize",
        "figure",
        "chart",
        "plot",
        "forest plot",
        "heatmap",
        "kaplan",
    ),
    "writing": (
        "论文",
        "撰写",
        "写作",
        "调查报告",
        "报告",
        "草稿",
        "摘要",
        "引言",
        "讨论",
        "imrad",
        "引用核验",
        "manuscript",
        "paper",
        "report",
        "write",
        "writing",
        "draft",
        "abstract",
        "introduction",
        "discussion",
        "citation check",
    ),
    "literature": (
        "文献",
        "检索",
        "证据",
        "重排",
        "综述",
        "相似病例",
        "pubmed",
        "literature",
        "evidence",
        "retrieve",
        "retrieval",
        "rerank",
        "systematic review",
        "references",
    ),
    "vision": (
        "影像",
        "图像理解",
        "看图",
        "图片",
        "病理切片",
        "影像报告",
        "胸片",
        "x光",
        "ct",
        "mri",
        "vision",
        "image understanding",
        "radiology",
        "medical image",
        "multimodal",
    ),
    "coding": (
        "代码",
        "编程",
        "脚本",
        "函数",
        "调试",
        "报错",
        "重构",
        "实现",
        "开发",
        "code",
        "coding",
        "program",
        "script",
        "debug",
        "refactor",
        "function",
        "python",
        "api",
    ),
}
AUXILIARY_CATEGORIES = {
    "data_analysis": ("visualization", "literature"),
    "visualization": ("data_analysis",),
    "writing": ("literature", "data_analysis"),
    "literature": ("writing", "data_analysis"),
    "vision": ("data_analysis",),
    "coding": ("data_analysis",),
}


@dataclass(frozen=True)
class ExpertStep:
    expert: str
    model: str
    skill_names: tuple[str, ...]
    role: str = "primary"
    supporting_model_ids: tuple[str, ...] = ()
    objective: str = ""
    step_id: str = ""
    depends_on: tuple[str, ...] = ()
    deployment: ModelDeploymentRef | None = None
    output_artifacts: tuple[str, ...] = ()
    required: bool = True
    cache: bool = False
    fallback_model: str = ""
    title: str = ""
    action_type: str = ""
    execution_channel: str = "agent"
    expected_artifacts: tuple[str, ...] = ()
    attempt: int = 0
    routing_reason: str = ""
    depth: int = 0

    def to_dict(self) -> dict[str, Any]:
        value = {
            "expert": self.expert,
            "model": self.model,
            "skill_names": list(self.skill_names),
            "role": self.role,
            "supporting_model_ids": list(self.supporting_model_ids),
            "objective": self.objective,
            "step_id": self.step_id,
            "depends_on": list(self.depends_on),
            "title": self.title,
            "action_type": self.action_type,
            "execution_channel": self.execution_channel,
            "expected_artifacts": list(self.expected_artifacts),
            "attempt": self.attempt,
            "routing_reason": self.routing_reason,
            "depth": self.depth,
        }
        if self.deployment is not None:
            value["deployment"] = self.deployment.to_dict()
        if self.output_artifacts:
            value["output_artifacts"] = list(self.output_artifacts)
        if not self.required:
            value["required"] = False
        if self.cache:
            value["cache"] = True
        if self.fallback_model:
            value["fallback_model"] = self.fallback_model
        return value


@dataclass
class RoutePlan:
    task: str
    category: str
    expert: str
    model: str
    skill_names: list[str]
    rationale: str
    gates_json: dict[str, Any]
    steps: list[ExpertStep] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.steps:
            self.steps = [ExpertStep(self.expert, self.model, tuple(self.skill_names))]
        used: set[str] = set()
        normalized = []
        for index, step in enumerate(self.steps, start=1):
            step_id = step.step_id.strip() or f"step-{index}"
            if step_id in used:
                raise ValueError(f"duplicate expert step id: {step_id}")
            used.add(step_id)
            normalized.append(dataclasses.replace(step, step_id=step_id))
        self.steps = normalized

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "category": self.category,
            "expert": self.expert,
            "model": self.model,
            "skill_names": list(self.skill_names),
            "rationale": self.rationale,
            "gates_json": self.gates_json,
            "steps": [step.to_dict() for step in self.steps],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RoutePlan":
        steps = [
            ExpertStep(
                str(step["expert"]),
                str(step["model"]),
                tuple(str(name) for name in step.get("skill_names", ())),
                str(step.get("role") or "primary"),
                tuple(str(model) for model in step.get("supporting_model_ids", ())),
                str(step.get("objective") or ""),
                str(step.get("step_id") or ""),
                tuple(str(item) for item in step.get("depends_on", ())),
                (
                    ModelDeploymentRef.from_dict(step["deployment"])
                    if isinstance(step.get("deployment"), Mapping)
                    else None
                ),
                tuple(str(name) for name in step.get("output_artifacts", ())),
                bool(step.get("required", True)),
                bool(step.get("cache", False)),
                str(step.get("fallback_model") or ""),
                str(step.get("title") or ""),
                str(step.get("action_type") or ""),
                str(step.get("execution_channel") or "agent"),
                tuple(str(name) for name in step.get("expected_artifacts", ())),
                int(step.get("attempt") or 0),
                str(step.get("routing_reason") or ""),
                int(step.get("depth") or 0),
            )
            for step in value.get("steps", ())
            if isinstance(step, Mapping)
        ]
        gates = value.get("gates_json") or {}
        if isinstance(gates, str):
            gates = json.loads(gates)
        return cls(
            str(value.get("task") or ""),
            str(value.get("category") or "coding"),
            str(value.get("expert") or MAIN_AGENT),
            str(value.get("model") or DEFAULT_MODEL),
            [str(name) for name in value.get("skill_names", ())],
            str(value.get("rationale") or ""),
            dict(gates),
            steps,
        )

    def to_graph(self, *, frame_id: str = "") -> dict[str, Any]:
        planning = self.gates_json.get("l2", {}).get("planning") or {}
        dag_mode = (
            self.gates_json.get("l2", {}).get("scheduling", {}).get("mode") == "dag"
        )
        nodes: list[dict[str, Any]] = [
            {
                "id": "task",
                "kind": "task",
                "label": self.task,
                "status": "done",
                "detail": "User routing request",
            },
            {
                "id": "gate:l1",
                "kind": "gate",
                "label": f"L1 category: {self.category}",
                "status": "done",
                "detail": self.gates_json.get("l1", {}).get("method", "keywords"),
            },
            {
                "id": "gate:l2",
                "kind": "gate",
                "label": f"L2 expert: {self.expert}",
                "status": "done",
                "detail": "Category-to-expert selection",
            },
            {
                "id": "gate:l3",
                "kind": "gate",
                "label": "L3 Skill allowlist",
                "status": "done",
                "detail": ", ".join(self.skill_names) or "main Agent defaults",
            },
        ]
        planner_model = str(planning.get("model") or self.model)
        planner_id = f"planner:{planner_model}"
        if planning:
            nodes.append(
                {
                    "id": planner_id,
                    "kind": "model",
                    "label": f"{planner_model} (planner)",
                    "status": (
                        "done" if planning.get("method") != "failed" else "failed"
                    ),
                    "detail": str(planning.get("method") or "deterministic"),
                    "model_id": planner_model,
                }
            )
        edges: list[dict[str, str]] = [
            {"from": "task", "to": "gate:l1", "label": "classify"},
            {"from": "gate:l1", "to": "gate:l2", "label": self.category},
            {"from": "gate:l2", "to": "gate:l3", "label": "select"},
        ]
        expert_counts: dict[str, int] = {}
        artifact_counts: dict[str, int] = {}
        model_counts: dict[str, int] = {}
        skill_counts: dict[tuple[str, str], int] = {}

        def indexed(prefix: str, value: str, counts: dict[Any, int], key: Any) -> str:
            counts[key] = counts.get(key, 0) + 1
            suffix = "" if counts[key] == 1 else f":{counts[key]}"
            return f"{prefix}:{value}{suffix}"

        expert_node_ids: dict[str, str] = {}
        previous_expert = planner_id if planning and not dag_mode else ""
        for index, step in enumerate(self.steps, start=1):
            expert_id = indexed("expert", step.expert, expert_counts, step.expert)
            expert_node_ids[step.step_id] = expert_id
            model_id = indexed("model", step.model, model_counts, step.model)
            artifact_id = indexed("artifact", step.expert, artifact_counts, step.expert)
            nodes.extend(
                [
                    {
                        "id": expert_id,
                        "kind": "expert",
                        "label": step.title or step.expert,
                        "status": "pending",
                        "detail": step.routing_reason or step.role,
                        "expert_id": step.expert,
                        "step_index": index,
                        "step_id": step.step_id,
                        "depends_on": list(step.depends_on),
                        "objective": step.objective,
                        "action_type": step.action_type,
                        "execution_channel": step.execution_channel,
                        "expected_artifacts": list(step.expected_artifacts),
                        "attempt": step.attempt,
                    },
                    {
                        "id": model_id,
                        "kind": "model",
                        "label": step.model,
                        "status": "pending",
                        "detail": f"Model for {step.expert}",
                        "model_id": step.model,
                        "step_index": index,
                    },
                    {
                        "id": artifact_id,
                        "kind": "artifact",
                        "label": f"Outputs: {step.expert}",
                        "status": "pending",
                        "detail": "Artifact versions produced by this step",
                        "filename": None,
                        "content_type": None,
                        "version_id": None,
                        "artifact_ref": None,
                        "artifact_url": None,
                        "model_id": step.model,
                        "expert_id": step.expert,
                        "skill_name": list(step.skill_names),
                        "step_index": index,
                    },
                ]
            )
            edges.extend(
                [
                    {
                        "from": "gate:l3",
                        "to": expert_id,
                        "label": step.role,
                    },
                    {"from": expert_id, "to": model_id, "label": "uses"},
                    {"from": expert_id, "to": artifact_id, "label": "produces"},
                ]
            )
            if dag_mode:
                for dependency in step.depends_on:
                    if dependency in expert_node_ids:
                        edges.append(
                            {
                                "from": expert_node_ids[dependency],
                                "to": expert_id,
                                "label": "depends_on",
                            }
                        )
            elif previous_expert:
                edges.append(
                    {
                        "from": previous_expert,
                        "to": expert_id,
                        "label": "plans" if previous_expert == planner_id else "then",
                    }
                )
            previous_expert = expert_id
            for skill_name in step.skill_names:
                key = (step.expert, skill_name)
                skill_id = indexed(
                    "skill", f"{step.expert}:{skill_name}", skill_counts, key
                )
                nodes.append(
                    {
                        "id": skill_id,
                        "kind": "skill",
                        "label": skill_name,
                        "status": "pending",
                        "detail": f"Allowed only for {step.expert}",
                        "skill_name": skill_name,
                        "step_index": index,
                    }
                )
                edges.append({"from": expert_id, "to": skill_id, "label": "activates"})
            for supporting_model in step.supporting_model_ids:
                supporting_id = indexed(
                    "model", supporting_model, model_counts, supporting_model
                )
                nodes.append(
                    {
                        "id": supporting_id,
                        "kind": "model",
                        "label": supporting_model,
                        "status": "pending",
                        "detail": f"Supporting model for {step.expert}",
                        "model_id": supporting_model,
                        "step_index": index,
                    }
                )
                edges.append(
                    {
                        "from": expert_id,
                        "to": supporting_id,
                        "label": "supports",
                    }
                )
        statuses = {node["id"]: node["status"] for node in nodes}
        return {
            "frame_id": frame_id,
            "status": "pending",
            "nodes": nodes,
            "edges": edges,
            "statuses": statuses,
            "route": self.to_dict(),
        }


class RoutingClassifier:
    def __init__(
        self,
        registry: RoutingRegistry | None = None,
        *,
        chat_fn: Callable[..., Mapping[str, Any]] | None = None,
        llm_config: Any = None,
        default_model: str = DEFAULT_MODEL,
    ) -> None:
        self.registry = registry or RoutingRegistry()
        self.chat_fn = chat_fn
        self.llm_config = llm_config
        self.default_model = default_model

    def keyword_scores(self, task: str) -> dict[str, list[str]]:
        lowered = str(task or "").casefold()
        return {
            category: [word for word in CATEGORY_KEYWORDS[category] if word in lowered]
            for category in CATEGORY_ORDER
        }

    def deterministic_category(self, task: str) -> str | None:
        scores = self.keyword_scores(task)
        matches = [
            (len(scores[category]), -index, category)
            for index, category in enumerate(CATEGORY_ORDER)
            if scores[category]
        ]
        return max(matches)[2] if matches else None

    def classify(
        self,
        task: str,
        *,
        use_llm_planner: bool = True,
        schedule: str = "sequential",
    ) -> RoutePlan:
        task = str(task or "").strip()
        if not task:
            raise ValueError("task is required")
        if schedule not in {"sequential", "dag", "auto"}:
            raise ValueError("schedule must be sequential, dag, or auto")
        scores = self.keyword_scores(task)
        category = self.deterministic_category(task)
        auxiliary: list[str] = []
        method = "keywords"
        llm_error = ""
        planning: dict[str, Any] = {}
        composite = bool(
            scores["data_analysis"] and (scores["visualization"] or scores["writing"])
        )
        if composite and category is not None:
            auxiliary = [
                candidate
                for candidate in ("visualization", "writing")
                if candidate != category and scores[candidate]
            ]
            planning = {
                "gate": "composite_steps",
                "model": self.default_model,
                "llm_called": use_llm_planner,
                "method": "llm" if use_llm_planner else "deterministic",
                "rejected": [],
            }
            steps: list[ExpertStep] = []
            if use_llm_planner:
                try:
                    steps, rejected = self._plan_with_default_model(task)
                    planning["rejected"] = rejected
                except Exception as error:  # noqa: BLE001 - planning must not stop work
                    planning["fallback_reason"] = type(error).__name__
            if len(steps) < 2:
                if use_llm_planner:
                    planning["method"] = "deterministic_fallback"
                steps = self._deterministic_composite_steps(scores)
        else:
            if category is None:
                method = "llm"
                category, auxiliary, llm_error = self._classify_with_default_model(task)
            else:
                for candidate in AUXILIARY_CATEGORIES[category]:
                    if scores[candidate]:
                        auxiliary.append(candidate)
                        break
            primary_step = self._step_for(category, "primary")
            steps = [primary_step]
            steps.extend(
                self._step_for(candidate, "auxiliary")
                for candidate in auxiliary
                if candidate != category
            )
        scheduling: dict[str, Any] = {}
        if schedule in {"dag", "auto"} and len(steps) > 1:
            from openai4s.routing.scheduler import apply_dag_schedule, dag_shape

            dag_steps = apply_dag_schedule(
                steps, self.registry, default_model=self.default_model
            )
            shape = dag_shape(dag_steps)
            if schedule == "dag" or shape["max_parallel_width"] > 1:
                steps = dag_steps
                scheduling = {"mode": "dag", **shape}
            else:
                steps = dag_steps
                scheduling = {
                    "mode": "sequential",
                    "requested": "auto",
                    "reason": "no_parallel_width",
                    "shape": shape,
                }
        elif schedule == "auto":
            scheduling = {
                "mode": "sequential",
                "requested": "auto",
                "reason": "single_step",
            }
        primary = steps[0]
        skill_names = list(
            dict.fromkeys(name for step in steps for name in step.skill_names)
        )
        rationale = (
            f"L1 {method} selected {category}; L2 selected {primary.expert}; "
            "L3 restricted activation to the selected experts' Skill allowlists."
        )
        if planning:
            rationale += f" Composite planning used {planning['method']}."
        if scheduling:
            rationale += " DAG scheduling uses isolated expert sessions, dependency-aware fusion, and explicit logical validation."
        if llm_error:
            rationale += f" Default-model classification was unavailable: {llm_error}."
        gates = {
            "l1": {
                "gate": "category",
                "category": category,
                "method": method,
                "matches": scores,
                "llm_called": method == "llm",
                "model": self.default_model if method == "llm" else None,
                "auxiliary_categories": auxiliary,
                "composite_intent": composite,
            },
            "l2": {
                "gate": "expert",
                "primary": primary.expert,
                "auxiliary": [step.expert for step in steps[1:]],
                "steps": [step.to_dict() for step in steps],
                **({"planning": planning} if planning else {}),
                **({"scheduling": scheduling} if scheduling else {}),
            },
            "l3": {
                "gate": "skill",
                "whitelist": True,
                "skill_names": skill_names,
                "by_expert": {step.expert: list(step.skill_names) for step in steps},
                "by_step": [list(step.skill_names) for step in steps],
                "common_skills": sorted(COMMON_SKILLS),
                "main_agent_unrestricted": primary.expert == MAIN_AGENT,
            },
        }
        return RoutePlan(
            task,
            str(category or "coding"),
            primary.expert,
            primary.model,
            skill_names,
            rationale,
            gates,
            steps,
        )

    route = classify

    def _deterministic_composite_steps(
        self, scores: Mapping[str, list[str]]
    ) -> list[ExpertStep]:
        objectives = {
            "data_analysis": "Build and analyze the requested clinical data network.",
            "literature": "Retrieve and rerank literature evidence independently of the clinical analysis.",
            "visualization": "Visualize the analytical results and key relationships.",
            "writing": "Fuse the analysis, literature evidence, and figures into a manuscript.",
        }
        steps = []
        for category in ("data_analysis", "literature", "visualization", "writing"):
            if not scores[category]:
                continue
            role = "primary" if not steps else "auxiliary"
            steps.append(
                dataclasses.replace(
                    self._step_for(category, role), objective=objectives[category]
                )
            )
        return steps

    def _plan_with_default_model(
        self, task: str
    ) -> tuple[list[ExpertStep], list[dict[str, str]]]:
        response = self._call_composite_planner(task)
        content = response.get("content", "") if isinstance(response, Mapping) else ""
        if not content and isinstance(response, Mapping):
            message = response.get("message") or {}
            content = message.get("content", "") if isinstance(message, Mapping) else ""
        value = _json_object(str(content))
        raw_steps = value.get("steps")
        if not isinstance(raw_steps, list):
            raise ValueError("planner response must contain a steps list")
        steps: list[ExpertStep] = []
        rejected: list[dict[str, str]] = []
        for index, raw in enumerate(raw_steps):
            if not isinstance(raw, Mapping):
                rejected.append({"step": str(index + 1), "field": "step"})
                continue
            expert_id = str(raw.get("expert") or "")
            profile = self.registry.get_expert(expert_id)
            if profile is None and expert_id != MAIN_AGENT:
                rejected.append(
                    {"step": str(index + 1), "field": "expert", "value": expert_id}
                )
                continue
            default_model = (
                self.default_model
                if profile is None
                else self.registry.resolve_model_id(profile.model_id)
            )
            model = str(raw.get("model") or "")
            if self.registry.get_model(model) is None:
                rejected.append(
                    {"step": str(index + 1), "field": "model", "value": model}
                )
                model = default_model
            declared = set(profile.skill_names) if profile is not None else set()
            allowed = declared | COMMON_SKILLS
            raw_skills = raw.get("skill_names", ())
            if not isinstance(raw_skills, (list, tuple)):
                rejected.append({"step": str(index + 1), "field": "skill_names"})
                raw_skills = ()
            skills = []
            for name in raw_skills:
                skill_name = str(name)
                if skill_name not in allowed:
                    rejected.append(
                        {
                            "step": str(index + 1),
                            "field": "skill",
                            "value": skill_name,
                        }
                    )
                elif skill_name not in skills:
                    skills.append(skill_name)
            role = str(raw.get("role") or "")
            if role not in {"primary", "auxiliary"}:
                rejected.append(
                    {"step": str(index + 1), "field": "role", "value": role}
                )
                role = "primary" if not steps else "auxiliary"
            supporting = (
                ()
                if profile is None
                else tuple(
                    self.registry.resolve_model_id(model_id)
                    for model_id in profile.supporting_model_ids
                )
            )
            raw_dependencies = raw.get("depends_on", ())
            if not isinstance(raw_dependencies, (list, tuple)):
                rejected.append({"step": str(index + 1), "field": "depends_on"})
                raw_dependencies = ()
            steps.append(
                ExpertStep(
                    expert_id,
                    model,
                    tuple(skills),
                    role,
                    supporting,
                    str(raw.get("objective") or "").strip(),
                    str(raw.get("step_id") or f"step-{index + 1}"),
                    tuple(str(item) for item in raw_dependencies),
                )
            )
        if len(steps) < 2:
            raise ValueError("composite planner returned fewer than two valid steps")
        return steps, rejected

    def _call_composite_planner(self, task: str) -> Mapping[str, Any]:
        chat_fn = self.chat_fn
        if chat_fn is None:
            from openai4s.llm import chat

            chat_fn = chat
        cfg = self.llm_config
        if cfg is None:
            from openai4s.config import get_config

            cfg = get_config().llm
        cfg = dataclasses.replace(
            cfg,
            model=self.default_model,
            timeout_s=min(float(getattr(cfg, "timeout_s", 30.0)), 15.0),
        )
        catalog = {
            "models": [profile.id for profile in self.registry.list_models()],
            "experts": [profile.to_dict() for profile in self.registry.list_experts()],
            "common_skills": sorted(COMMON_SKILLS),
        }
        prompt = (
            "Plan this composite research task as an ordered sequence of expert steps. "
            "Choose each step's model and Skills only from this catalog. Return only "
            'JSON: {"steps":[{"expert":"...","model":"...","skill_names":[],'
            '"role":"primary|auxiliary","objective":"...","step_id":"step-1",'
            '"depends_on":[]}]}. Use at least two steps. Independent literature '
            "retrieval and data analysis should be separate root steps; visualization "
            "depends on analysis, and writing depends on every evidence-producing step. "
            "Reference earlier step_id values in depends_on.\n\nCatalog:\n"
            + json.dumps(catalog, ensure_ascii=False)
            + "\n\nTask:\n"
            + task
        )
        return chat_fn(
            [{"role": "user", "content": prompt}],
            cfg,
            max_tokens=768,
            temperature=0,
            tools=None,
        )

    def _step_for(self, category: str, role: str) -> ExpertStep:
        if category not in CATEGORIES:
            category = "coding"
        expert_id = CATEGORY_EXPERTS[category]
        if expert_id == MAIN_AGENT:
            return ExpertStep(MAIN_AGENT, self.default_model, (), role)
        profile = self.registry.get_expert(expert_id)
        if profile is None:
            return ExpertStep(MAIN_AGENT, self.default_model, (), role)
        return ExpertStep(
            profile.id,
            self.registry.resolve_model_id(profile.model_id),
            profile.skill_names,
            role,
            tuple(
                self.registry.resolve_model_id(model_id)
                for model_id in profile.supporting_model_ids
            ),
        )

    def _classify_with_default_model(self, task: str) -> tuple[str, list[str], str]:
        try:
            response = self._call_classifier(task)
            content = (
                response.get("content", "") if isinstance(response, Mapping) else ""
            )
            if not content and isinstance(response, Mapping):
                message = response.get("message") or {}
                content = (
                    message.get("content", "") if isinstance(message, Mapping) else ""
                )
            value = _json_object(str(content))
            category = str(value.get("category") or "")
            if category not in CATEGORIES:
                raise ValueError("category is not supported")
            auxiliary = [
                str(candidate)
                for candidate in value.get("auxiliary_categories", ())
                if str(candidate) in CATEGORIES and str(candidate) != category
            ][:1]
            return category, auxiliary, ""
        except Exception as error:  # noqa: BLE001 - deterministic fallback is explicit
            return "coding", [], type(error).__name__

    def _call_classifier(self, task: str) -> Mapping[str, Any]:
        chat_fn = self.chat_fn
        if chat_fn is None:
            from openai4s.llm import chat

            chat_fn = chat
        cfg = self.llm_config
        if cfg is None:
            from openai4s.config import get_config

            cfg = get_config().llm
        cfg = dataclasses.replace(
            cfg,
            model=self.default_model,
            timeout_s=min(float(getattr(cfg, "timeout_s", 30.0)), 15.0),
        )
        prompt = (
            "Classify the task into exactly one primary category: "
            + ", ".join(CATEGORY_ORDER)
            + ". Optionally name at most one auxiliary_categories entry. "
            'Return only JSON: {"category":"...","auxiliary_categories":[]}.\n\nTask:\n'
            + task
        )
        return chat_fn(
            [{"role": "user", "content": prompt}],
            cfg,
            max_tokens=160,
            temperature=0,
            tools=None,
        )


def _json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        value = json.loads(stripped)
    except ValueError:
        start, end = stripped.find("{"), stripped.rfind("}")
        if start < 0 or end <= start:
            raise
        value = json.loads(stripped[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("classifier response must be a JSON object")
    return value


__all__ = [
    "CATEGORY_KEYWORDS",
    "CATEGORY_ORDER",
    "ExpertStep",
    "RoutePlan",
    "RoutingClassifier",
]
