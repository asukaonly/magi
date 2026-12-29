"""Image Generation Tool - Generate images via LLM provider APIs."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.image_generation import (
    ImageGenAuthError,
    ImageGenContentFilteredError,
    ImageGenInvalidParameterError,
    ImageGenProviderError,
    ImageGenRateLimitError,
    ImageGenTimeoutError,
)
from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ToolSchema,
    ToolResult,
    ToolParameter,
    ParameterType,
    ToolErrorCode,
)
from magi_plugin_sdk.storage_models.chat_asset_keys import is_safe_chat_asset_component

DEFAULT_IMAGE_GENERATION_TIMEOUT_SECONDS = 180


class ImageGenerationTool(CapabilityTool):
    """Generate images from text prompts using configured image generation models."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="image-generation",
            description=(
                "Generate images from text descriptions using the configured "
                "image generation model. The model must be configured in "
                "Settings → Models → Image Generation before use.\n\n"
                "Returns generated image metadata and chat attachment metadata."
            ),
            category="generation",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="prompt",
                    type=ParameterType.STRING,
                    description="A detailed text description of the image to generate.",
                    required=True,
                ),
                ToolParameter(
                    name="reference_attachment_ids",
                    type=ParameterType.ARRAY,
                    array_item_type=ParameterType.STRING,
                    description="Current chat image attachment IDs to edit, in reference order.",
                ),
                ToolParameter(
                    name="size",
                    type=ParameterType.STRING,
                    description=(
                        "Image dimensions. Common values: '1024x1024' (square), "
                        "'1536x1024' (landscape), '1024x1536' (portrait)."
                    ),
                    required=False,
                    default="1024x1024",
                ),
                ToolParameter(
                    name="quality",
                    type=ParameterType.STRING,
                    description="Generation quality: 'auto', 'high', 'medium', or 'low'.",
                    required=False,
                    default="auto",
                    enum=["auto", "high", "medium", "low"],
                ),
            ],
            examples=[
                {
                    "input": {"prompt": "A serene mountain landscape at sunset"},
                    "output": "Generated image saved to workspace",
                },
            ],
            timeout=DEFAULT_IMAGE_GENERATION_TIMEOUT_SECONDS,
            dangerous=False,
            effect_class="external_write",
            effect_replay_policy="reconcilable",
            tags=["image", "generation", "creative"],
            metadata={"search_terms": ["生成图片", "画图", "绘制插图", "生成海报", "参考图", "插画", "illustration", "artwork"]},
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, reason = await super().validate_parameters(parameters)
        if not valid:
            return False, reason
        if parameters.keys() - {"prompt", "reference_attachment_ids", "quality", "size"}:
            return False, "Unexpected image generation parameters."
        if not parameters["prompt"].strip():
            return False, "A prompt is required to generate an image."
        keys = parameters.get("reference_attachment_ids", [])
        if len(keys) > 16 or not all(isinstance(key, str) and is_safe_chat_asset_component(key) for key in keys):
            return False, "Expected up to 16 valid image attachment IDs."
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        generate = context.services.generate_images
        if generate is None:
            return ToolResult(
                success=False, error_code=ToolErrorCode.PROVIDER_NOT_CONFIGURED.value,
                error="Image generation requires an enabled provider and model.", metadata={"effect_state": "none"},
            )
        try:
            images = await generate()
        except ImageGenProviderError as exc:
            return ToolResult(
                success=False, error=exc.message, error_code=self._tool_error_code_for_image_error(exc),
                metadata=self._error_metadata(exc),
                operation_status="uncertain" if (
                    isinstance(exc, ImageGenTimeoutError) or exc.code == "image_delivery_failed"
                ) else None,
            )
        except PermissionError:
            return ToolResult(
                success=False, error="Image generation was stopped because the authorized scope changed.",
                error_code=ToolErrorCode.POLICY_BLOCKED.value, metadata={"effect_state": "none"},
            )
        artifacts = images.artifacts
        attachments = images.chat_attachments
        paths = [item["path"] for item in artifacts]
        revised = next((item["revised_prompt"] for item in artifacts if item.get("revised_prompt")), None)
        summary = self._success_summary(
            model=images.model, saved_paths=paths, artifacts=artifacts,
            chat_attachments=attachments, revised_prompt=revised,
        )
        return ToolResult(
            success=True, data=self._success_data(
                summary=summary, model=images.model, saved_paths=paths,
                artifacts=artifacts, chat_attachments=attachments, revised_prompt=revised,
            ),
        )

    @staticmethod
    def _success_summary(
        *,
        model: str,
        saved_paths: list[str],
        artifacts: list[dict[str, Any]],
        chat_attachments: list[dict[str, object]],
        revised_prompt: Any,
    ) -> str:
        summary_parts = [
            f"Generated {len(artifacts)} image(s) using model '{model}'.",
        ]
        if chat_attachments:
            summary_parts.append(
                f"Attached {len(chat_attachments)} generated image(s) to the reply."
            )
        elif saved_paths:
            summary_parts.append(f"Saved to: {saved_paths[0]}")
        if revised_prompt:
            summary_parts.append(f"Revised prompt: {revised_prompt}")
        return " ".join(summary_parts)

    def _success_data(
        self,
        *,
        summary: str,
        saved_paths: list[str],
        model: str,
        artifacts: list[dict[str, Any]],
        chat_attachments: list[dict[str, object]],
        revised_prompt: Any,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "summary": summary,
            "message": summary,
            "paths": saved_paths,
            "model": model,
            "artifacts": artifacts,
            "chat_attachments": chat_attachments,
        }
        if revised_prompt:
            data["revised_prompt"] = revised_prompt
        asset_refs = self._build_attachment_asset_refs(chat_attachments)
        if asset_refs:
            data["assistant_payload"] = {"asset_refs": asset_refs}
        return data

    @staticmethod
    def _build_attachment_asset_refs(
        attachments: list[dict[str, object]],
    ) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        for attachment in attachments:
            attachment_id = str(attachment.get("attachment_id") or "").strip()
            if not attachment_id:
                continue
            refs.append(
                {
                    "asset_ref_id": f"chat_attachment:{attachment_id}",
                    "attachment_id": attachment_id,
                    "source_type": "chat_attachment",
                    "kind": attachment.get("kind") or "image",
                    "original_name": attachment.get("original_name"),
                    "display_name": attachment.get("original_name"),
                    "resolution_state": "resolved",
                }
            )
        return refs

    @staticmethod
    def _tool_error_code_for_image_error(exc: ImageGenProviderError) -> str:
        if isinstance(exc, ImageGenAuthError):
            return ToolErrorCode.AUTH_REQUIRED.value
        if isinstance(exc, ImageGenRateLimitError):
            return ToolErrorCode.RATE_LIMITED.value
        if isinstance(exc, ImageGenContentFilteredError):
            return ToolErrorCode.POLICY_BLOCKED.value
        if isinstance(exc, ImageGenInvalidParameterError):
            return ToolErrorCode.INVALID_PARAMETERS.value
        if isinstance(exc, ImageGenTimeoutError):
            return ToolErrorCode.TIMEOUT.value
        return ToolErrorCode.EXECUTION_ERROR.value

    @staticmethod
    def _error_metadata(exc: ImageGenProviderError) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        if isinstance(exc, ImageGenRateLimitError):
            metadata["effect_state"] = "none"
        if exc.status_code is not None:
            metadata["status_code"] = exc.status_code
        if exc.code:
            metadata["provider_code"] = exc.code
        if isinstance(exc, ImageGenInvalidParameterError):
            if exc.field:
                metadata["field"] = exc.field
            if exc.allowed_values:
                metadata["allowed_values"] = exc.allowed_values
        return metadata
