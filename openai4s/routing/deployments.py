"""Immutable model-deployment references used by routing plans and execution."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class ModelDeploymentRef:
    profile_id: str = ""
    revision: int = 0
    provider: str = ""
    model: str = ""
    base_url: str = ""
    requested_model: str = ""

    @property
    def frozen_binding(self) -> tuple[str, int]:
        return self.profile_id, self.revision

    def to_dict(self) -> dict[str, Any]:
        value = {
            "profile_id": self.profile_id,
            "revision": self.revision,
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
        }
        if self.requested_model and self.requested_model != self.model:
            value["requested_model"] = self.requested_model
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ModelDeploymentRef":
        return cls(
            str(value.get("profile_id") or ""),
            int(value.get("revision") or 0),
            str(value.get("provider") or ""),
            str(value.get("model") or ""),
            str(value.get("base_url") or ""),
            str(value.get("requested_model") or ""),
        )


def _revision_config(
    profile: Mapping[str, Any], revision: int
) -> dict[str, Any] | None:
    for entry in profile.get("revisions") or []:
        if int(entry.get("revision") or 0) == revision:
            return dict(entry)
    return None


def _profile_ref(profile: Mapping[str, Any]) -> ModelDeploymentRef:
    profile_id = str(profile.get("id") or "")
    revision = int(profile.get("revision") or 0) or 1
    recorded = _revision_config(profile, revision) or {
        field: str(profile.get(field) or "")
        for field in ("provider", "base_url", "model")
    }
    return ModelDeploymentRef(
        profile_id=profile_id,
        revision=revision,
        provider=str(recorded.get("provider") or ""),
        model=str(recorded.get("model") or ""),
        base_url=str(recorded.get("base_url") or ""),
    )


def resolve_deployment(
    requested_model: str,
    profiles: list[Mapping[str, Any]],
    *,
    active_profile_id: str = "",
    default_provider: str = "",
    default_model: str = "",
) -> ModelDeploymentRef:
    requested_model = str(requested_model or "").strip()
    live = [profile for profile in profiles if not profile.get("deleted_at")]
    exact = [
        profile for profile in live if str(profile.get("id") or "") == requested_model
    ]
    matches = exact or [
        profile
        for profile in live
        if str(profile.get("model") or "").strip() == requested_model
    ]
    if len(matches) > 1 and active_profile_id:
        active = [
            profile
            for profile in matches
            if str(profile.get("id") or "") == active_profile_id
        ]
        if active:
            matches = active
    if len(matches) > 1:
        raise ValueError(
            f"more than one model profile matches {requested_model!r}; "
            "routing requires an exact profile id"
        )
    if matches:
        return _profile_ref(matches[0])
    return ModelDeploymentRef(
        provider=str(default_provider or ""),
        model=str(default_model or requested_model),
        requested_model=requested_model,
    )


def bind_plan_deployments(plan: Any, store: Any, cfg: Any) -> Any:
    """Resolve every step to an immutable profile revision or the global config."""

    if (
        store is None
        or cfg is None
        or not callable(getattr(store, "list_model_profiles", None))
    ):
        return plan
    profiles = list(store.list_model_profiles())
    active_id = str(store.get_setting("active_model_profile") or "")
    provider = str(getattr(getattr(cfg, "llm", None), "provider", "") or "")
    default_model = str(getattr(getattr(cfg, "llm", None), "model", "") or "")
    steps = []
    for step in plan.steps:
        deployment = step.deployment or resolve_deployment(
            step.model,
            profiles,
            active_profile_id=active_id,
            default_provider=provider,
            default_model=default_model,
        )
        steps.append(
            dataclasses.replace(
                step,
                model=deployment.model or step.model,
                deployment=deployment,
            )
        )
    return dataclasses.replace(plan, steps=steps)


__all__ = ["ModelDeploymentRef", "bind_plan_deployments", "resolve_deployment"]
