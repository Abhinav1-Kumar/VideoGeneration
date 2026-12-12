"""Capability data for known models (the model catalog is code, not a table).

Capabilities were gathered from third-party aggregators and blogs in December 2026 (see docs/PROVIDERS.md)
and are marked verified=False. Check each against the vendor's official docs before relying on it,
then set verified=True. Prices are fal.ai's listed prices (December 2026) where fal serves the model.
"""

from __future__ import annotations

from .base import MediaKind, ModelCapabilities

VIDEO = MediaKind.VIDEO
IMAGE = MediaKind.IMAGE

_COMMON_IMAGE_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4", "21:9")

VIDEO_MODELS: tuple[ModelCapabilities, ...] = (
    ModelCapabilities(
        model_id="veo-3.1", vendor="google", kind=VIDEO, display_name="Google Veo 3.1",
        durations_s=(4, 6, 8), resolutions=("720p", "1080p"), aspect_ratios=("16:9", "9:16"), fps=24,
        supports_start_frame=True, supports_end_frame=True, max_reference_images=3, refs_with_frames=False,
        native_audio=True, cost_per_second=0.20, cost_per_second_with_audio=0.40,
        notes="Last frame is a loose guide; adherence is tighter on 4s clips. Paid tier only.",
    ),
    ModelCapabilities(
        model_id="veo-3.1-fast", vendor="google", kind=VIDEO, display_name="Google Veo 3.1 Fast",
        durations_s=(4, 6, 8), resolutions=("720p", "1080p"), aspect_ratios=("16:9", "9:16"), fps=24,
        supports_start_frame=True, supports_end_frame=True, max_reference_images=0,
        native_audio=True, cost_per_second=0.10, cost_per_second_with_audio=0.15,
    ),
    ModelCapabilities(
        model_id="kling-3.0", vendor="kling", kind=VIDEO, display_name="Kling 3.0",
        durations_s=tuple(range(3, 16)), resolutions=("720p", "1080p"), aspect_ratios=("16:9", "9:16", "1:1"),
        supports_start_frame=True, supports_end_frame=True, max_reference_images=0,
        native_audio=True, cost_per_second=0.112, cost_per_second_with_audio=0.168,
        notes="Supports multi-prompt timed beats. Reference images may live on the separate O1/Omni endpoint.",
    ),
    ModelCapabilities(
        model_id="kling-o1", vendor="kling", kind=VIDEO, display_name="Kling O1 (first-last frame)",
        durations_s=(5, 10), resolutions=("1080p",), aspect_ratios=("16:9", "9:16", "1:1"),
        supports_start_frame=True, supports_end_frame=True, max_reference_images=7, refs_with_frames=False,
        cost_per_second=0.112,
        notes="Requires both start and end frames; images min 300px, max 10MB.",
    ),
    ModelCapabilities(
        model_id="kling-2.6-pro", vendor="kling", kind=VIDEO, display_name="Kling 2.6 Pro",
        durations_s=(5, 10), resolutions=("1080p",), aspect_ratios=("16:9", "9:16", "1:1"),
        supports_start_frame=True, supports_end_frame=True,
        native_audio=True, audio_with_end_frame=False,
        cost_per_second=0.07, cost_per_second_with_audio=0.14,
    ),
    ModelCapabilities(
        model_id="seedance-2.0", vendor="bytedance", kind=VIDEO, display_name="ByteDance Seedance 2.0",
        durations_s=tuple(range(4, 16)), resolutions=("480p", "720p", "1080p"), aspect_ratios=("16:9", "9:16", "1:1"),
        fps=24, supports_start_frame=True, supports_end_frame=True, max_reference_images=9, refs_with_frames=False,
        native_audio=True, cost_per_second=0.30,  # 720p; 1080p is ~$0.68/s

    ),
    ModelCapabilities(
        model_id="runway-gen-4.5", vendor="runway", kind=VIDEO, display_name="Runway Gen-4.5",
        durations_s=tuple(range(2, 11)), resolutions=("720p",), aspect_ratios=("16:9", "9:16"), fps=24,
        supports_start_frame=True, supports_end_frame=False, cost_per_second=0.12,
        notes="End-frame support unclear across sources; treated as unsupported.",
    ),
    ModelCapabilities(
        model_id="luma-ray-3.2", vendor="luma", kind=VIDEO, display_name="Luma Ray 3.2",
        durations_s=(5,), resolutions=("540p", "720p", "1080p"), aspect_ratios=("16:9", "9:16", "1:1"), fps=24,
        supports_start_frame=True, supports_end_frame=True,
        cost_per_second=0.06,  # 720p; 540p $0.03/s, 1080p $0.24/s
        notes="Up to 16 keyframes at chosen frame indices; 10s needs multi-keyframe input.",
    ),
    ModelCapabilities(
        model_id="hailuo-02", vendor="minimax", kind=VIDEO, display_name="MiniMax Hailuo-02",
        durations_s=(6, 10), resolutions=("768p", "1080p"), aspect_ratios=("16:9", "9:16", "1:1"),
        supports_start_frame=True, supports_end_frame=True, cost_per_second=0.045,  # 768p; 1080p (6 s only) $0.08/s

        notes="10s only at 768p. Output resolution follows the first frame.",
    ),
    ModelCapabilities(
        model_id="wan-2.1-flf2v", vendor="alibaba", kind=VIDEO, display_name="Wan 2.1 FLF2V 14B (open weights)",
        durations_s=(5,), resolutions=("480p", "720p"), aspect_ratios=("16:9", "9:16"),
        supports_start_frame=True, supports_end_frame=True,
        notes="Apache 2.0, self-hostable. Prompts work best in Chinese.",
    ),
)

IMAGE_MODELS: tuple[ModelCapabilities, ...] = (
    ModelCapabilities(
        model_id="nano-banana-pro", vendor="google", kind=IMAGE, display_name="Nano Banana Pro (Gemini 3 Pro Image)",
        resolutions=("1K", "2K", "4K"),
        aspect_ratios=("1:1", "3:2", "2:3", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"),
        max_reference_images=14, cost_per_image=0.15,  # 4K costs double

    ),
    ModelCapabilities(
        model_id="nano-banana-2", vendor="google", kind=IMAGE, display_name="Nano Banana 2 (Gemini 3.1 Flash Image)",
        resolutions=("0.5K", "1K", "2K", "4K"), aspect_ratios=_COMMON_IMAGE_RATIOS,
        max_reference_images=14, cost_per_image=0.08,
    ),
    ModelCapabilities(
        model_id="flux-2-pro", vendor="bfl", kind=IMAGE, display_name="FLUX.2 [pro]",
        resolutions=("1K", "2K"), aspect_ratios=_COMMON_IMAGE_RATIOS,
        max_reference_images=8, cost_per_image=0.03,
        notes="Billed per megapixel (~$0.03/MP); reference images also billed.",
    ),
    ModelCapabilities(
        model_id="flux-2-flex", vendor="bfl", kind=IMAGE, display_name="FLUX.2 [flex]",
        resolutions=("1K", "2K"), aspect_ratios=_COMMON_IMAGE_RATIOS,
        max_reference_images=8, cost_per_image=0.05,
    ),
    ModelCapabilities(
        model_id="seedream-4.5", vendor="bytedance", kind=IMAGE, display_name="ByteDance Seedream 4.5",
        resolutions=("1K", "2K", "4K"), aspect_ratios=_COMMON_IMAGE_RATIOS,
        max_reference_images=10, cost_per_image=0.04,
    ),
)

ALL_MODELS: tuple[ModelCapabilities, ...] = VIDEO_MODELS + IMAGE_MODELS
