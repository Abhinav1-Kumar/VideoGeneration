"""Direct vendor adapters. Placeholders only: each declares which catalog models it would serve.

Implement one only when going direct beats the aggregator (price, rate limits or features), and
move it into its own module when you do.
"""

from __future__ import annotations

from ..base import GenerationRequest, JobStatus, Provider
from ..catalog import ALL_MODELS


class _VendorProvider(Provider):
    vendor: str = ""
    docs_url: str = ""

    def __init__(self, api_key: str):
        super().__init__([m for m in ALL_MODELS if m.vendor == self.vendor])
        self._api_key = api_key

    async def submit(self, request: GenerationRequest) -> str:
        self.validate(request)
        raise NotImplementedError(f"{type(self).__name__}.submit: see {self.docs_url}")

    async def get_status(self, job_id: str) -> JobStatus:
        raise NotImplementedError(f"{type(self).__name__}.get_status: see {self.docs_url}")


class GoogleProvider(_VendorProvider):
    """Veo 3.1 and Nano Banana through the Gemini API (or Vertex AI)."""
    name, vendor, docs_url = "google", "google", "https://ai.google.dev/gemini-api/docs"


class KlingProvider(_VendorProvider):
    name, vendor, docs_url = "kling", "kling", "https://kling.ai"


class ByteDanceProvider(_VendorProvider):
    """Seedance (video) and Seedream (image) through BytePlus / Volcengine."""
    name, vendor, docs_url = "bytedance", "bytedance", "https://www.byteplus.com"


class RunwayProvider(_VendorProvider):
    name, vendor, docs_url = "runway", "runway", "https://docs.dev.runwayml.com"


class LumaProvider(_VendorProvider):
    name, vendor, docs_url = "luma", "luma", "https://docs.lumalabs.ai"


class MiniMaxProvider(_VendorProvider):
    name, vendor, docs_url = "minimax", "minimax", "https://platform.minimax.io/docs"


class BflProvider(_VendorProvider):
    """FLUX.2 from Black Forest Labs."""
    name, vendor, docs_url = "bfl", "bfl", "https://docs.bfl.ai"
