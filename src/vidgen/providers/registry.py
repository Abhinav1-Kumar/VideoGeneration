"""Routes model IDs to providers and selects models by capability."""

from __future__ import annotations

from .base import REQUIRE_END_FRAME, CapabilityError, MediaKind, ModelCapabilities, Provider


class ProviderRegistry:
    """One route per model at a time. Routing is configuration: swap a model from
    `fal` to a direct vendor adapter, or to `mock` in tests, without touching pipeline code."""

    def __init__(self) -> None:
        self._routes: dict[str, Provider] = {}

    def register(self, provider: Provider, model_ids: list[str] | None = None) -> None:
        """Route `model_ids` (default: every model the provider serves) to `provider`. Later calls win."""
        for model_id in model_ids or [m.model_id for m in provider.models]:
            provider.capabilities(model_id)  # raises if the provider doesn't serve it
            self._routes[model_id] = provider

    def provider_for(self, model_id: str) -> Provider:
        try:
            return self._routes[model_id]
        except KeyError:
            raise CapabilityError(f"no provider registered for model {model_id!r}") from None

    def capabilities(self, model_id: str) -> ModelCapabilities:
        return self.provider_for(model_id).capabilities(model_id)

    def find_models(
        self,
        kind: MediaKind,
        *,
        resolution: str | None = None,
        aspect_ratio: str | None = None,
        duration_s: float | None = None,
        min_reference_images: int = 0,
        needs_audio: bool = False,
        require_end_frame: bool = REQUIRE_END_FRAME,
    ) -> list[ModelCapabilities]:
        """Registered models that satisfy every given constraint, cheapest first (unknown cost last)."""
        out = []
        for model_id, provider in self._routes.items():
            c = provider.capabilities(model_id)
            if c.kind is not kind:
                continue
            if resolution and c.resolutions and resolution not in c.resolutions:
                continue
            if aspect_ratio and c.aspect_ratios and aspect_ratio not in c.aspect_ratios:
                continue
            if c.max_reference_images < min_reference_images:
                continue
            if kind is MediaKind.VIDEO:
                if duration_s is not None and c.durations_s and duration_s not in c.durations_s:
                    continue
                if require_end_frame and not c.supports_end_frame:
                    continue
                if needs_audio and not c.native_audio:
                    continue
                if needs_audio and require_end_frame and not c.audio_with_end_frame:
                    continue
            out.append(c)

        def cost_key(c: ModelCapabilities) -> float:
            cost = c.cost_per_image if kind is MediaKind.IMAGE else c.cost_per_second
            return float("inf") if cost is None else cost

        return sorted(out, key=cost_key)
