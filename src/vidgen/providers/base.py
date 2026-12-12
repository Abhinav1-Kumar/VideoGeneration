"""Provider-neutral contracts for image and video generation.

Everything the pipeline knows about an external model goes through these types:
- ModelCapabilities: what a model can do (data, from catalog.py)
- ImageRequest / VideoRequest: what we ask for
- Provider: a route to one or more models (a vendor API, an aggregator such as fal, or the mock)

Generation is modelled as submit -> poll because video jobs take minutes. Image providers that
answer synchronously can complete the job inside submit().
"""

from __future__ import annotations

import abc
import asyncio
import enum
import time
from dataclasses import dataclass, field

# Every model is assumed to support an end frame for now. Flip to False to make
# the end frame optional across validation and model selection.
REQUIRE_END_FRAME = True


class MediaKind(enum.StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class JobState(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    MODERATED = "moderated"

    @property
    def is_terminal(self) -> bool:
        return self in (JobState.SUCCEEDED, JobState.FAILED, JobState.MODERATED)


@dataclass(frozen=True)
class ModelCapabilities:
    """Static description of one model. `model_id` is our neutral ID, not a vendor endpoint."""

    model_id: str
    vendor: str
    kind: MediaKind
    display_name: str
    resolutions: tuple[str, ...] = ()
    aspect_ratios: tuple[str, ...] = ()
    max_reference_images: int = 0
    # Video only
    durations_s: tuple[float, ...] = ()
    fps: int | None = None
    supports_start_frame: bool = False
    supports_end_frame: bool = False
    refs_with_frames: bool = True  # can reference images be sent together with start/end frames?
    native_audio: bool = False
    audio_with_end_frame: bool = True  # e.g. Kling 2.6 cannot do both
    # Pricing (USD, approximate)
    cost_per_second: float | None = None
    cost_per_second_with_audio: float | None = None
    cost_per_image: float | None = None
    # Bookkeeping
    verified: bool = False  # True once specs are checked against the vendor's official docs
    notes: str = ""

    def estimate_cost(self, *, duration_s: float = 0.0, with_audio: bool = False, n: int = 1) -> float | None:
        if self.kind is MediaKind.IMAGE:
            return None if self.cost_per_image is None else self.cost_per_image * n
        rate = self.cost_per_second_with_audio if with_audio and self.cost_per_second_with_audio else self.cost_per_second
        return None if rate is None else rate * duration_s * n


@dataclass(frozen=True)
class MediaRef:
    """A pointer to input media: a local path, an https URL or an object-storage URI."""

    uri: str
    mime_type: str = "image/png"


@dataclass(frozen=True)
class ImageRequest:
    model_id: str
    prompt: str
    aspect_ratio: str = "16:9"
    resolution: str = "1K"
    reference_images: tuple[MediaRef, ...] = ()
    negative_prompt: str | None = None
    seed: int | None = None


@dataclass(frozen=True)
class VideoRequest:
    model_id: str
    prompt: str  # the shot's motion prompt, not the whole screenplay
    start_frame: MediaRef
    end_frame: MediaRef | None
    duration_s: float
    resolution: str = "720p"
    aspect_ratio: str = "16:9"
    generate_audio: bool = False
    reference_images: tuple[MediaRef, ...] = ()
    negative_prompt: str | None = None
    seed: int | None = None


GenerationRequest = ImageRequest | VideoRequest


@dataclass(frozen=True)
class GeneratedMedia:
    uri: str
    mime_type: str
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    has_audio: bool = False
    seed: int | None = None


@dataclass
class JobStatus:
    job_id: str
    state: JobState
    outputs: list[GeneratedMedia] = field(default_factory=list)
    error: str | None = None
    retryable: bool = False
    cost: float | None = None
    raw: dict = field(default_factory=dict)  # untouched provider payload, for debugging


class CapabilityError(ValueError):
    """The request asks for something the model cannot do. Not retryable: fix the plan."""


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def validate_request(request: GenerationRequest, caps: ModelCapabilities, *, require_end_frame: bool = REQUIRE_END_FRAME) -> None:
    """Raise CapabilityError if `request` is not something `caps` can produce."""
    problems: list[str] = []

    def check(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(msg)

    check(request.model_id == caps.model_id, f"request is for {request.model_id}, capabilities are for {caps.model_id}")
    if caps.resolutions:
        check(request.resolution in caps.resolutions, f"resolution {request.resolution!r} not in {caps.resolutions}")
    if caps.aspect_ratios:
        check(request.aspect_ratio in caps.aspect_ratios, f"aspect ratio {request.aspect_ratio!r} not in {caps.aspect_ratios}")
    check(len(request.reference_images) <= caps.max_reference_images,
          f"{len(request.reference_images)} reference images > max {caps.max_reference_images}")

    if isinstance(request, ImageRequest):
        check(caps.kind is MediaKind.IMAGE, f"{caps.model_id} is not an image model")
    else:
        check(caps.kind is MediaKind.VIDEO, f"{caps.model_id} is not a video model")
        if caps.durations_s:
            check(request.duration_s in caps.durations_s, f"duration {request.duration_s}s not in {caps.durations_s}")
        check(caps.supports_start_frame, f"{caps.model_id} does not accept a start frame")
        if request.end_frame is not None:
            check(caps.supports_end_frame, f"{caps.model_id} does not accept an end frame")
        elif require_end_frame:
            problems.append("end frame is required")
        if request.reference_images and not caps.refs_with_frames:
            problems.append(f"{caps.model_id} cannot combine reference images with start/end frames")
        if request.generate_audio:
            check(caps.native_audio, f"{caps.model_id} cannot generate audio")
            if request.end_frame is not None:
                check(caps.audio_with_end_frame, f"{caps.model_id} cannot generate audio when an end frame is given")

    if problems:
        raise CapabilityError("; ".join(problems))


class Provider(abc.ABC):
    """A route to one or more models. Subclasses implement submit() and get_status()."""

    name: str = "provider"

    def __init__(self, models: list[ModelCapabilities] | tuple[ModelCapabilities, ...]):
        self._models = {m.model_id: m for m in models}

    @property
    def models(self) -> list[ModelCapabilities]:
        return list(self._models.values())

    def capabilities(self, model_id: str) -> ModelCapabilities:
        try:
            return self._models[model_id]
        except KeyError:
            raise CapabilityError(f"provider {self.name!r} does not serve model {model_id!r}") from None

    def validate(self, request: GenerationRequest) -> ModelCapabilities:
        caps = self.capabilities(request.model_id)
        validate_request(request, caps)
        return caps

    @abc.abstractmethod
    async def submit(self, request: GenerationRequest) -> str:
        """Start a job and return the provider's job ID. Must call self.validate(request) first."""

    @abc.abstractmethod
    async def get_status(self, job_id: str) -> JobStatus:
        """Return the current state; outputs are filled in once the job succeeds."""

    async def generate(self, request: GenerationRequest, *, poll_interval_s: float = 2.0, timeout_s: float = 900.0) -> JobStatus:
        """Convenience: submit and poll until done. The orchestrator should use submit/get_status directly."""
        job_id = await self.submit(request)
        deadline = time.monotonic() + timeout_s
        while True:
            status = await self.get_status(job_id)
            if status.state.is_terminal:
                return status
            if time.monotonic() > deadline:
                raise ProviderError(f"{self.name} job {job_id} timed out after {timeout_s}s", retryable=True)
            await asyncio.sleep(poll_interval_s)


# ---------- helpers ----------

_VIDEO_SHORT_SIDE = {"360p": 360, "480p": 480, "540p": 540, "720p": 720, "768p": 768, "1080p": 1080, "4k": 2160}
_IMAGE_LONG_SIDE = {"0.5K": 512, "1K": 1024, "2K": 2048, "4K": 4096}


def dimensions(resolution: str, aspect_ratio: str) -> tuple[int, int]:
    """Pixel size for a resolution label and an aspect ratio such as '16:9'. Rounded to even numbers."""
    w_ratio, h_ratio = (int(x) for x in aspect_ratio.split(":"))
    if resolution in _VIDEO_SHORT_SIDE:
        short = _VIDEO_SHORT_SIDE[resolution]
        w, h = (short * w_ratio / h_ratio, short) if w_ratio >= h_ratio else (short, short * h_ratio / w_ratio)
    elif resolution in _IMAGE_LONG_SIDE:
        long = _IMAGE_LONG_SIDE[resolution]
        w, h = (long, long * h_ratio / w_ratio) if w_ratio >= h_ratio else (long * w_ratio / h_ratio, long)
    else:
        raise CapabilityError(f"unknown resolution label {resolution!r}")
    return int(round(w / 2) * 2), int(round(h / 2) * 2)
