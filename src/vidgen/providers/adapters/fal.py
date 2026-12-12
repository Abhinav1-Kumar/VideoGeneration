"""fal.ai adapter: one integration (one API key) that reaches most catalog models.

Protocol (fal queue API, https://fal.ai/docs/model-endpoints/queue):
- submit: POST https://queue.fal.run/{endpoint} with the model's input JSON and `Authorization: Key <FAL_KEY>`;
  the answer carries `request_id`, `status_url` and `response_url`. We keep `response_url` as our job id.
- poll: GET `status_url` → IN_QUEUE | IN_PROGRESS | COMPLETED; a failed request is COMPLETED with `error`/`error_type`.
- result: GET `response_url` → the model's output JSON (`{"video": {"url": …}}` or `{"images": [{"url": …}]}`),
  or the model's error (422 `content_policy_violation` = moderated).

Input images (start/end frames, references) are local files; they are sent inline as base64 data URIs, which fal
accepts wherever a URL is expected (fine for our frame sizes; the request limit is 64 MiB).

Each model's endpoint and input fields are data (`VIDEO_ENDPOINTS`, `IMAGE_ENDPOINTS`), taken from each endpoint's
fal page in December 2026. Models fal doesn't serve (or whose page we couldn't confirm) are left out; asking for
them raises a CapabilityError. fal doesn't return the price, so `cost` is our catalog estimate.
"""

from __future__ import annotations

import base64
import logging
import math
import mimetypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..base import (
    CapabilityError,
    GeneratedMedia,
    GenerationRequest,
    ImageRequest,
    JobState,
    JobStatus,
    MediaRef,
    ModelCapabilities,
    Provider,
    ProviderError,
    VideoRequest,
    dimensions,
)
from ..catalog import ALL_MODELS

log = logging.getLogger(__name__)

QUEUE_URL = "https://queue.fal.run"
RETRYABLE_ERROR_TYPES = {"request_timeout", "startup_timeout", "runner_server_error", "internal_error"}


@dataclass(frozen=True)
class VideoEndpoint:
    endpoint: str
    start_field: str  # start frame
    end_field: str  # end frame
    duration: str = "{}"  # how the duration is written: "{}s" → "8s", "{}" → "8"; None-able via send_duration
    send_duration: bool = True
    aspect_ratio: bool = False  # the endpoint takes `aspect_ratio`
    resolution: dict[str, str] | None = None  # our label → the endpoint's `resolution` value; None = no field
    audio: bool = False  # the endpoint takes `generate_audio` (always sent: several default to true)
    negative_prompt: bool = False
    seed: bool = False


@dataclass(frozen=True)
class ImageEndpoint:
    text_to_image: str
    edit: str  # used when reference images are given (`image_urls`)
    size: str  # "resolution" (aspect_ratio + "1K"/"2K"/…) | "image_size" ({"width", "height"})
    min_pixels: int = 0  # image_size endpoints with a minimum output size
    extra: dict[str, Any] = field(default_factory=dict)


_VEO = dict(start_field="first_frame_url", end_field="last_frame_url", duration="{}s", aspect_ratio=True,
            resolution={"720p": "720p", "1080p": "1080p"}, audio=True, negative_prompt=True, seed=True)

VIDEO_ENDPOINTS: dict[str, VideoEndpoint] = {
    "veo-3.1": VideoEndpoint("fal-ai/veo3.1/first-last-frame-to-video", **_VEO),
    "veo-3.1-fast": VideoEndpoint("fal-ai/veo3.1/fast/first-last-frame-to-video", **_VEO),
    # Kling: no aspect ratio or resolution fields, the output follows the start frame
    "kling-3.0": VideoEndpoint("fal-ai/kling-video/v3/pro/image-to-video", "start_image_url", "end_image_url",
                               audio=True, negative_prompt=True),
    "kling-o1": VideoEndpoint("fal-ai/kling-video/o1/image-to-video", "start_image_url", "end_image_url"),
    "kling-2.6-pro": VideoEndpoint("fal-ai/kling-video/v2.6/pro/image-to-video", "start_image_url", "end_image_url",
                                   audio=True, negative_prompt=True),
    "seedance-2.0": VideoEndpoint("bytedance/seedance-2.0/image-to-video", "image_url", "end_image_url",
                                  aspect_ratio=True, resolution={"480p": "480p", "720p": "720p", "1080p": "1080p"},
                                  audio=True),
    "luma-ray-3.2": VideoEndpoint("luma/agent/ray/v3.2/image-to-video", "image_url", "end_image_url", duration="{}s",
                                  aspect_ratio=True, resolution={"540p": "540p", "720p": "720p", "1080p": "1080p"}),
    # Hailuo-02: 768p on the standard endpoint (6 or 10 s); 1080p on the pro endpoint (6 s, no duration field)
    "hailuo-02": VideoEndpoint("fal-ai/minimax/hailuo-02/standard/image-to-video", "image_url", "end_image_url",
                               resolution={"768p": "768P"}),
}
HAILUO_1080P = VideoEndpoint("fal-ai/minimax/hailuo-02/pro/image-to-video", "image_url", "end_image_url",
                             send_duration=False)

IMAGE_ENDPOINTS: dict[str, ImageEndpoint] = {
    "nano-banana-pro": ImageEndpoint("fal-ai/nano-banana-pro", "fal-ai/nano-banana-pro/edit", "resolution",
                                     extra={"num_images": 1, "output_format": "png"}),
    "nano-banana-2": ImageEndpoint("fal-ai/nano-banana-2", "fal-ai/nano-banana-2/edit", "resolution",
                                   extra={"num_images": 1, "output_format": "png"}),
    "flux-2-pro": ImageEndpoint("fal-ai/flux-2-pro", "fal-ai/flux-2-pro/edit", "image_size",
                                extra={"output_format": "png"}),
    "flux-2-flex": ImageEndpoint("fal-ai/flux-2-flex", "fal-ai/flux-2-flex/edit", "image_size",
                                 extra={"output_format": "png"}),
    # Seedream 4.5 wants at least 2560×1440 pixels in total
    "seedream-4.5": ImageEndpoint("fal-ai/bytedance/seedream/v4.5/text-to-image", "fal-ai/bytedance/seedream/v4.5/edit",
                                  "image_size", min_pixels=2560 * 1440, extra={"num_images": 1}),
}

# Kept for docs and tests: our model id → the endpoint fal serves it on.
FAL_ENDPOINTS: dict[str, str] = {**{k: v.endpoint for k, v in VIDEO_ENDPOINTS.items()},
                                 **{k: v.text_to_image for k, v in IMAGE_ENDPOINTS.items()}}


class FalProvider(Provider):
    name = "fal"

    def __init__(self, api_key: str, models: tuple[ModelCapabilities, ...] = ALL_MODELS,
                 client: httpx.AsyncClient | None = None, queue_url: str = QUEUE_URL):
        super().__init__([m for m in models if m.model_id in FAL_ENDPOINTS])
        self._headers = {"Authorization": f"Key {api_key}"}
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0))
        self._queue_url = queue_url.rstrip("/")
        self._jobs: dict[str, tuple[str, GenerationRequest]] = {}  # job id → (status url, request)

    # ------------------------------------------------------------------ submit

    async def submit(self, request: GenerationRequest) -> str:
        caps = self.validate(request)
        endpoint, body = self.build_input(request)
        log.debug("fal submit %s (%s): %s", endpoint, caps.model_id, _redact(body))
        resp = await self._request("POST", f"{self._queue_url}/{endpoint}", json=body)
        if resp.status_code >= 400:
            raise _http_error(resp, f"submit to {endpoint}")
        data = resp.json()
        response_url = data.get("response_url") or f"{self._queue_url}/{_app(endpoint)}/requests/{data['request_id']}"
        status_url = data.get("status_url") or f"{response_url}/status"
        self._jobs[response_url] = (status_url, request)
        log.info("fal job %s queued on %s", data.get("request_id"), endpoint)
        return response_url

    def build_input(self, request: GenerationRequest) -> tuple[str, dict[str, Any]]:
        """The endpoint and input JSON for a request (public for tests and debugging)."""
        if isinstance(request, VideoRequest):
            return self._video_input(request)
        return self._image_input(request)

    def _video_input(self, req: VideoRequest) -> tuple[str, dict[str, Any]]:
        spec = VIDEO_ENDPOINTS[req.model_id]
        if req.model_id == "hailuo-02" and req.resolution == "1080p":
            if req.duration_s != 6:
                raise CapabilityError("hailuo-02 makes only 6 s clips at 1080p")
            spec = HAILUO_1080P
        body: dict[str, Any] = {"prompt": req.prompt, spec.start_field: _data_uri(req.start_frame)}
        if req.end_frame is not None:
            body[spec.end_field] = _data_uri(req.end_frame)
        if spec.send_duration:
            body["duration"] = spec.duration.format(_int(req.duration_s))
        if spec.aspect_ratio:
            body["aspect_ratio"] = req.aspect_ratio
        if spec.resolution is not None:
            if req.resolution not in spec.resolution:
                raise CapabilityError(f"{req.model_id} on fal has no {req.resolution} ({sorted(spec.resolution)})")
            body["resolution"] = spec.resolution[req.resolution]
        if spec.audio:
            body["generate_audio"] = req.generate_audio
        if spec.negative_prompt and req.negative_prompt:
            body["negative_prompt"] = req.negative_prompt
        if spec.seed and req.seed is not None:
            body["seed"] = req.seed
        return spec.endpoint, body

    def _image_input(self, req: ImageRequest) -> tuple[str, dict[str, Any]]:
        spec = IMAGE_ENDPOINTS[req.model_id]
        body: dict[str, Any] = {"prompt": req.prompt, **spec.extra}
        if spec.size == "resolution":
            body.update(aspect_ratio=req.aspect_ratio, resolution=req.resolution)
        else:
            width, height = dimensions(req.resolution, req.aspect_ratio)
            if width * height < spec.min_pixels:
                scale = math.sqrt(spec.min_pixels / (width * height))
                width, height = (int(math.ceil(width * scale / 2) * 2), int(math.ceil(height * scale / 2) * 2))
            body["image_size"] = {"width": width, "height": height}
        if req.seed is not None:
            body["seed"] = req.seed
        if req.reference_images:
            body["image_urls"] = [_data_uri(r) for r in req.reference_images]
            return spec.edit, body
        return spec.text_to_image, body

    # ------------------------------------------------------------------ poll

    async def get_status(self, job_id: str) -> JobStatus:
        status_url, request = self._jobs.get(job_id) or (f"{job_id}/status", None)
        resp = await self._request("GET", status_url)
        if resp.status_code >= 400:
            raise _http_error(resp, "status")
        data = resp.json()
        state = data.get("status")
        if state == "IN_QUEUE":
            return JobStatus(job_id, JobState.QUEUED, raw=data)
        if state == "IN_PROGRESS":
            return JobStatus(job_id, JobState.RUNNING, raw=data)
        if state != "COMPLETED":
            return JobStatus(job_id, JobState.FAILED, error=f"unknown fal status {state!r}", raw=data)
        if data.get("error"):
            error_type = data.get("error_type") or ""
            moderated = error_type == "content_policy_violation"
            return JobStatus(job_id, JobState.MODERATED if moderated else JobState.FAILED,
                             error=f"{error_type or 'error'}: {data['error']}",
                             retryable=error_type in RETRYABLE_ERROR_TYPES, raw=data)
        return await self._result(job_id, request)

    async def _result(self, job_id: str, request: GenerationRequest | None) -> JobStatus:
        resp = await self._request("GET", job_id)
        if resp.status_code >= 400:
            body = _json(resp)
            if resp.status_code == 422 and _error_types(body) & {"content_policy_violation"}:
                return JobStatus(job_id, JobState.MODERATED, error=f"moderated: {_error_text(resp)}", raw=body)
            return JobStatus(job_id, JobState.FAILED, error=f"fal result {resp.status_code}: {_error_text(resp)}",
                             retryable=resp.status_code >= 500 or resp.status_code == 429, raw=body)
        data = resp.json()
        self._jobs.pop(job_id, None)
        try:
            outputs = _outputs(data, request)
        except (KeyError, IndexError, TypeError) as exc:
            return JobStatus(job_id, JobState.FAILED, error=f"unexpected fal output: {exc}", raw=data)
        cost = None
        if request is not None:
            caps = self.capabilities(request.model_id)
            cost = caps.estimate_cost(duration_s=getattr(request, "duration_s", 0.0),
                                      with_audio=getattr(request, "generate_audio", False))
        log.debug("fal result %s: %s", job_id, data)
        return JobStatus(job_id, JobState.SUCCEEDED, outputs=outputs, cost=cost, raw=data)

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            return await self._client.request(method, url, headers=self._headers, **kw)
        except httpx.HTTPError as exc:
            raise ProviderError(f"fal {method} {url}: {type(exc).__name__}: {exc}", retryable=True) from exc


# ---------------------------------------------------------------------------------------------------- helpers


def _outputs(data: dict[str, Any], request: GenerationRequest | None) -> list[GeneratedMedia]:
    if "video" in data:
        video = data["video"]
        mime = video.get("content_type") or "video/mp4"
        if not mime.startswith("video/"):  # some pages show placeholder content types
            mime = "video/mp4"
        return [GeneratedMedia(uri=video["url"], mime_type=mime,
                               duration_s=getattr(request, "duration_s", None),
                               has_audio=bool(getattr(request, "generate_audio", False)),
                               seed=data.get("seed"))]
    image = data["images"][0]
    mime = image.get("content_type") or mimetypes.guess_type(image["url"])[0] or "image/png"
    return [GeneratedMedia(uri=image["url"], mime_type=mime, width=image.get("width"), height=image.get("height"),
                           seed=data.get("seed"))]


def _data_uri(ref: MediaRef) -> str:
    if ref.uri.startswith(("http://", "https://", "data:")):
        return ref.uri
    data = Path(ref.uri).read_bytes()
    return f"data:{ref.mime_type};base64,{base64.b64encode(data).decode()}"


def _app(endpoint: str) -> str:
    """Status and result URLs use only owner/app, without the endpoint's sub-path."""
    return "/".join(endpoint.split("/")[:2])


def _int(seconds: float) -> int | float:
    return int(seconds) if float(seconds).is_integer() else seconds


def _json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return {"text": resp.text[:2000]}


def _error_types(body: Any) -> set[str]:
    items = body if isinstance(body, list) else (body.get("detail") if isinstance(body, dict) else None)
    if isinstance(items, list):
        return {i.get("type") for i in items if isinstance(i, dict)}
    return {body.get("type") or body.get("error_type")} if isinstance(body, dict) else set()


def _error_text(resp: httpx.Response) -> str:
    return str(_json(resp))[:1000]


def _http_error(resp: httpx.Response, what: str) -> ProviderError:
    body = _json(resp)
    retryable = resp.status_code >= 500 or resp.status_code == 429
    if resp.status_code in (401, 403):
        return ProviderError(f"fal {what}: {resp.status_code}, check FAL_KEY: {_error_text(resp)}")
    if "content_policy_violation" in _error_types(body):
        return ProviderError(f"fal {what}: moderated: {_error_text(resp)}")
    return ProviderError(f"fal {what}: HTTP {resp.status_code}: {_error_text(resp)}", retryable=retryable)


def _redact(body: dict[str, Any]) -> dict[str, Any]:
    """Logs show data URIs by size, not content."""
    def short(v: Any) -> Any:
        if isinstance(v, str) and v.startswith("data:"):
            return f"<{v[5:v.find(';')]} data URI, {len(v):,} chars>"
        if isinstance(v, list):
            return [short(x) for x in v]
        return v
    return {k: short(v) for k, v in body.items()}
