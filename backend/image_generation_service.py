"""Validated GPT Image 2.5 Sunburst subscription boundary for the pipeline."""

from __future__ import annotations

from dataclasses import dataclass
import base64
import io
import hashlib
from typing import Any, Callable

from PIL import Image

from .artifact_store import ArtifactStore
from .config import Settings
from .openai_integration import (
    CodexCredentialManager,
    GPT_IMAGE_MODEL,
    IMAGE_GENERATION_QUALITY,
    IMAGE_GENERATION_SIZE,
    OPENAI_MODEL,
    OpenAICancelled,
    OpenAIImageQuotaExceeded,
    OpenAIImageRateLimited,
    OpenAIIntegrationError,
    OpenAINotAuthenticated,
    OpenAIQuotaExhausted,
    OpenAIRateLimited,
    OpenAIReauthenticationRequired,
    OpenAIModelUnavailable,
    OpenAIProtocolError,
    OpenAIResponsesImageGenerator,
    RESPONSES_IMAGE_GENERATION_ROUTE,
)
from .render_contract import BASE_NAVY_RGB, CANVAS, TEMPLATE_QUALITY, quality_for_template, template_for_slide


class ImageGenerationError(RuntimeError):
    code = "image_generation_failed"


class ImageAspectRatioError(ImageGenerationError):
    code = "invalid_aspect_ratio"


class ImageGenerationUnavailable(ImageGenerationError):
    code = "image_generation_unavailable"


class ImageRateLimited(ImageGenerationError):
    code = "image_rate_limited"

    def __init__(self, message: str, *, reset_at: float | None = None):
        super().__init__(message)
        self.reset_at = reset_at


class ImageQuotaExceeded(ImageGenerationError):
    code = "image_quota_exhausted"

    def __init__(self, message: str, *, reset_at: float | None = None):
        super().__init__(message)
        self.reset_at = reset_at


class ImageGenerationCancelled(ImageGenerationError):
    code = "cancelled"


@dataclass(frozen=True)
class ImageCapability:
    available: bool
    model: str
    quality: str
    canvas: tuple[int, int]
    message: str


def image_capability(*, authenticated: bool = False,
                     provider_available: bool | None = None,
                     provider_message: str | None = None) -> dict[str, Any]:
    if not authenticated:
        return {
            "available": False,
            "status": "not_authenticated",
            "model": GPT_IMAGE_MODEL,
            "providerModel": GPT_IMAGE_MODEL,
            "mainlineModel": OPENAI_MODEL,
            "route": RESPONSES_IMAGE_GENERATION_ROUTE,
            "quality": IMAGE_GENERATION_QUALITY,
            "size": IMAGE_GENERATION_SIZE,
            "canvas": {"width": CANVAS["width"], "height": CANVAS["height"]},
            "qualityByTemplate": dict(TEMPLATE_QUALITY),
            "message": "Connect ChatGPT to enable GPT Image 2.5 Sunburst through the subscription image_generation tool.",
        }
    if provider_available is not True:
        return {
            "available": False,
            "status": "provider_unavailable",
            "model": GPT_IMAGE_MODEL,
            "providerModel": GPT_IMAGE_MODEL,
            "mainlineModel": OPENAI_MODEL,
            "route": RESPONSES_IMAGE_GENERATION_ROUTE,
            "quality": IMAGE_GENERATION_QUALITY,
            "size": IMAGE_GENERATION_SIZE,
            "canvas": {"width": CANVAS["width"], "height": CANVAS["height"]},
            "qualityByTemplate": dict(TEMPLATE_QUALITY),
            "message": provider_message or "The connected ChatGPT subscription does not currently expose the image_generation capability.",
        }
    return {
        "available": True,
        "status": "ready",
        "model": GPT_IMAGE_MODEL,
        "providerModel": GPT_IMAGE_MODEL,
        "mainlineModel": OPENAI_MODEL,
        "route": RESPONSES_IMAGE_GENERATION_ROUTE,
        "quality": IMAGE_GENERATION_QUALITY,
        "size": IMAGE_GENERATION_SIZE,
        "canvas": {"width": CANVAS["width"], "height": CANVAS["height"]},
        "qualityByTemplate": dict(TEMPLATE_QUALITY),
        "message": "GPT Image 2.5 Sunburst runs through the ChatGPT subscription image_generation tool; no API key or placeholder image is used.",
    }


class ImageGenerationService:
    """Generate, validate, and normalize images through the real provider."""

    def __init__(self, *, settings: Settings, artifacts: ArtifactStore,
                 provider: Callable[..., Any] | None = None):
        self.settings = settings
        self.artifacts = artifacts
        if provider is None:
            self.provider_owner = OpenAIResponsesImageGenerator(
                credentials=CodexCredentialManager(
                    auth_path=settings.openai_auth_file,
                    codex_command=settings.codex_command,
                ),
                timeout_seconds=min(300.0, float(settings.job_timeout_seconds)),
                codex_command=settings.codex_command,
            )
            self.provider = self.provider_owner.generate
        else:
            self.provider_owner = getattr(provider, "__self__", None)
            self.provider = provider

    def preflight(self) -> None:
        """Run an optional provider-level admission check once per image stage."""

        check = getattr(self.provider_owner, "preflight", None)
        if not callable(check):
            return
        try:
            check()
        except OpenAIImageQuotaExceeded as exc:
            raise ImageQuotaExceeded(str(exc), reset_at=exc.reset_at) from exc
        except (OpenAIImageRateLimited, OpenAIRateLimited) as exc:
            raise ImageRateLimited(str(exc), reset_at=exc.reset_at) from exc
        except (OpenAINotAuthenticated, OpenAIReauthenticationRequired,
                OpenAIModelUnavailable) as exc:
            raise ImageGenerationUnavailable(str(exc)) from exc
        except OpenAIIntegrationError as exc:
            raise ImageGenerationError(str(exc)) from exc

    @staticmethod
    def request_key(session_id: str, slide: dict[str, Any], *, plan_hash: str,
                    model: str = GPT_IMAGE_MODEL, attempt: int = 1) -> str:
        prompt_hash = hashlib.sha256(str(slide.get("image_prompt") or "").encode("utf-8")).hexdigest()
        effective_quality = quality_for_template(template_for_slide(slide))
        return f"{session_id}:{int(slide['number'])}:{plan_hash}:{prompt_hash}:{model}:{effective_quality}:{IMAGE_GENERATION_SIZE}:attempt-{max(1, int(attempt))}"

    def generate(self, *, session_id: str, slide: dict[str, Any], plan_hash: str,
                 attempt: int = 1,
                 cancel_event: Any = None,
                 on_progress: Callable[[dict[str, Any]], None] | None = None,
                 render_context: str | None = None,
                 reference_images: list[bytes] | None = None,
                 request_key_override: str | None = None) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            raise ImageGenerationCancelled("Image generation was cancelled before the provider request.")
        if self.provider is None:
            raise ImageGenerationUnavailable("The GPT Image 2.5 Sunburst subscription provider is not configured.")
        template = template_for_slide(slide)
        quality = quality_for_template(template)
        try:
            return self.provider(
                prompt=str(slide["image_prompt"]),
                negative_prompt=str(slide.get("negative_prompt") or ""),
                model=GPT_IMAGE_MODEL,
                quality=quality,
                size=IMAGE_GENERATION_SIZE,
                request_key=(
                    str(request_key_override)
                    if request_key_override
                    else self.request_key(session_id, slide, plan_hash=plan_hash, attempt=attempt)
                ),
                cancel_event=cancel_event,
                on_progress=on_progress,
                render_context=str(render_context or ""),
                reference_images=list(reference_images or []),
            )
        except OpenAICancelled as exc:
            raise ImageGenerationCancelled("Image generation was cancelled.") from exc
        except OpenAIImageQuotaExceeded as exc:
            raise ImageQuotaExceeded(str(exc), reset_at=exc.reset_at) from exc
        except (OpenAIImageRateLimited, OpenAIRateLimited) as exc:
            raise ImageRateLimited(str(exc), reset_at=exc.reset_at) from exc
        except (OpenAINotAuthenticated, OpenAIReauthenticationRequired,
                OpenAIModelUnavailable) as exc:
            raise ImageGenerationUnavailable(str(exc)) from exc
        except OpenAIQuotaExhausted as exc:
            raise ImageQuotaExceeded(str(exc)) from exc
        except OpenAIProtocolError as exc:
            # The image stream can surface a transient provider overload as a
            # protocol-level ``response.failed`` event instead of the normal
            # rate-limit error envelope. Reclassify only those explicit
            # transient messages so the job-level retry can recover the same
            # slide without weakening permanent protocol failures.
            message = str(exc)
            lowered = message.casefold()
            if any(marker in lowered for marker in (
                "overloaded", "try again later", "temporarily unavailable",
            )):
                raise ImageRateLimited(message) from exc
            raise ImageGenerationError(message) from exc
        except OpenAIIntegrationError as exc:
            raise ImageGenerationError(str(exc)) from exc

    def generate_reference(self, *, session_id: str, prompt: str,
                           request_key: str, negative_prompt: str = "",
                           reference_images: list[bytes] | None = None,
                           cancel_event: Any = None) -> dict[str, Any]:
        """Use the same real image route for a continuity sheet or probe.

        Reference sheets are not slides and therefore never enter the slide
        database. They still pass through the same provider/error boundary,
        canvas normalization, provenance, and request-key discipline.
        """

        slide = {
            "number": 1,
            "template": "full_scene",
            "image_prompt": str(prompt),
            "negative_prompt": str(negative_prompt or ""),
        }
        return self.generate(
            session_id=session_id,
            slide=slide,
            plan_hash=str(request_key),
            attempt=1,
            cancel_event=cancel_event,
            reference_images=list(reference_images or []),
            request_key_override=str(request_key),
        )

    def prepare_artifact(self, response: Any, *, slide: dict[str, Any]) -> dict[str, Any]:
        """Validate and normalize provider bytes without adding visual layers."""
        if isinstance(response, (bytes, bytearray, memoryview)):
            raw = bytes(response)
            provider_request_id = None
            usage = {}
            provider_model = None
            route = None
            revised_prompt = None
        elif isinstance(response, dict):
            encoded = response.get("b64_json") or response.get("bytes")
            if isinstance(encoded, str):
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except (ValueError, TypeError) as exc:
                    raise ImageGenerationError("The image provider returned invalid base64 data.") from exc
            elif isinstance(encoded, (bytes, bytearray, memoryview)):
                raw = bytes(encoded)
            else:
                raise ImageGenerationError("The image provider returned no image bytes.")
            provider_request_id = str(response.get("request_id") or "") or None
            usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
            provider_model = str(response.get("provider_model") or "") or None
            route = str(response.get("route") or "") or None
            revised_prompt = str(response.get("revised_prompt") or "") or None
        else:
            raise ImageGenerationError("The image provider returned an unsupported response shape.")
        if not raw or len(raw) > 20 * 1024 * 1024:
            raise ImageGenerationError("The image provider returned an empty or oversized image.")
        result = self._normalize_image_bytes(raw, reject_non_16_9=True)
        return {
            "bytes": result, "width": CANVAS["width"], "height": CANVAS["height"],
            "provider_request_id": provider_request_id, "usage": usage,
            "provider_model": provider_model, "route": route,
            "revised_prompt": revised_prompt,
        }

    @staticmethod
    def _normalize_image_bytes(raw: bytes, *, reject_non_16_9: bool = True) -> bytes:
        """Decode provider bytes, reject non-16:9 outputs, and normalize to 1536x864."""

        try:
            with Image.open(io.BytesIO(raw)) as source:
                source.load()
                if source.width <= 0 or source.height <= 0:
                    raise ImageGenerationError("The image provider returned invalid dimensions.")
                target_ratio = CANVAS["width"] / CANVAS["height"]
                actual_ratio = source.width / source.height
                if reject_non_16_9 and (source.width <= source.height or abs(actual_ratio - target_ratio) > 0.03):
                    raise ImageAspectRatioError(
                        f"Generated image must be 16:9 landscape ({CANVAS['width']}x{CANVAS['height']}), "
                        f"got {source.width}x{source.height}."
                    )
                rgb = source.convert("RGB")
                target_size = (CANVAS["width"], CANVAS["height"])
                if rgb.size != target_size:
                    rgb = rgb.resize(target_size, resample=Image.Resampling.LANCZOS)
                output = io.BytesIO()
                rgb.save(output, format="PNG", optimize=True)
                return output.getvalue()
        except ImageGenerationError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            raise ImageGenerationError("The image provider returned bytes that could not be decoded.") from exc

    def prepare_preview(self, raw: bytes) -> dict[str, Any]:
        """Normalize an optional provider partial before it reaches the browser."""

        if not isinstance(raw, (bytes, bytearray, memoryview)):
            raise ImageGenerationError("The image preview is not byte data.")
        normalized = self._normalize_image_bytes(bytes(raw), reject_non_16_9=False)
        return {
            "bytes": normalized,
            "width": CANVAS["width"],
            "height": CANVAS["height"],
        }
