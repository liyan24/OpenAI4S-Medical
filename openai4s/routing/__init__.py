"""Dynamic model/expert routing and execution-graph projections."""

from openai4s.routing.classifier import RoutePlan, RoutingClassifier
from openai4s.routing.deployments import ModelDeploymentRef
from openai4s.routing.executor import ExecutionGraph, RoutingExecutor
from openai4s.routing.policy import RoutingPolicy, ShadowEvaluation, TaskAssessment
from openai4s.routing.registry import ExpertProfile, ModelProfile, RoutingRegistry
from openai4s.routing.scheduler import dag_shape, dependency_errors

__all__ = [
    "ExecutionGraph",
    "ExpertProfile",
    "ModelDeploymentRef",
    "ModelProfile",
    "RoutePlan",
    "RoutingClassifier",
    "RoutingExecutor",
    "RoutingPolicy",
    "RoutingRegistry",
    "ShadowEvaluation",
    "TaskAssessment",
    "dag_shape",
    "dependency_errors",
]
