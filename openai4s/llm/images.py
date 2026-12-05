"""Explicit OpenAI-compatible image generation, separate from chat/vision."""

from __future__ import annotations

import base64
import binascii
import os
from typing import Any, Callable, Mapping

import openai4s.llm.transport as transport
from openai4s.llm.models import LLMError

MAX_IMAGE_BYTES = 20 * 1024 * 1024
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"RIFF", "image/webp", ".webp"),
)


def image_type(payload: bytes) -> tuple[str, str]:
    if len(payload) > MAX_IMAGE_BYTES:
        raise LLMError("generated image exceeds the 20 MiB limit")
    for signature, content_type, extension in _SIGNATURES:
        if payload.startswith(signature):
            if extension == ".webp" and payload[8:12] != b"WEBP":
                continue
            return content_type, extension
    raise LLMError("image response did not contain a supported PNG, JPEG or WebP image")


def generate_image(
    prompt: str,
    cfg: Any,
    *,
    model: str,
    size: str = "1024x1024",
    post_json: Callable[..., Mapping[str, Any]] | None = None,
) -> tuple[bytes, str, str]:
    if not str(prompt or "").strip():
        raise ValueError("image prompt is required")
    if not str(model or "").strip():
        raise ValueError("image_generation model is required")
    if post_json is None:
        post_json = transport.bind_call_context(
            transport.post_json, provider=cfg.provider
        )
    base = str(cfg.base_url or "").rstrip("/")
    if not base:
        from openai4s.llm.registry import provider_spec

        base = str(provider_spec(cfg.provider)["base_url"]).rstrip("/")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": os.environ.get("OPENAI4S_LLM_USER_AGENT", "OpenAI4S"),
    }
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = post_json(
        f"{base}/images/generations",
        {
            "model": model,
            "prompt": prompt,
            "size": size,
            "response_format": "b64_json",
        },
        headers,
        cfg.timeout_s,
    )
    try:
        item = body["data"][0]
        encoded = item["b64_json"]
        payload = base64.b64decode(encoded, validate=True)
    except (KeyError, IndexError, TypeError, ValueError, binascii.Error) as error:
        raise LLMError(
            "image endpoint must return data[0].b64_json; URL responses are not accepted"
        ) from error
    content_type, extension = image_type(payload)
    return payload, content_type, extension


__all__ = ["MAX_IMAGE_BYTES", "generate_image", "image_type"]
