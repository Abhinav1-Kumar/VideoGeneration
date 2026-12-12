"""fal adapter against a fake fal queue (httpx.MockTransport): request mapping, polling, results, errors."""

import asyncio
import base64
import json

import httpx
import pytest

from vidgen.providers import CapabilityError, ImageRequest, JobState, MediaRef, ProviderError, VideoRequest
from vidgen.providers.adapters.fal import FalProvider

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


class FakeFal:
    """Records submissions; each job goes IN_QUEUE → IN_PROGRESS → COMPLETED, then returns `result`."""

    def __init__(self, result=None, result_status=200, status_error=None):
        self.submitted: list[tuple[str, dict]] = []
        self.polls = 0
        self.result = result if result is not None else {"video": {"url": "https://v3.fal.media/out.mp4",
                                                                   "content_type": "video/mp4"}}
        self.result_status, self.status_error = result_status, status_error
        self.auth: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth.add(request.headers.get("authorization", ""))
        path = request.url.path
        if request.method == "POST":
            self.submitted.append((path.lstrip("/"), json.loads(request.content)))
            app = "/".join(path.strip("/").split("/")[:2])
            base = f"https://queue.fal.run/{app}/requests/req-1"
            return httpx.Response(200, json={"request_id": "req-1", "response_url": base,
                                             "status_url": f"{base}/status"})
        if path.endswith("/status"):
            self.polls += 1
            status = ["IN_QUEUE", "IN_PROGRESS"][self.polls - 1] if self.polls < 3 else "COMPLETED"
            body = {"status": status, "request_id": "req-1"}
            if status == "COMPLETED" and self.status_error:
                body.update(error=self.status_error[1], error_type=self.status_error[0])
            return httpx.Response(200 if status == "COMPLETED" else 202, json=body)
        return httpx.Response(self.result_status, json=self.result)


def provider(fake):
    return FalProvider("test-key", client=httpx.AsyncClient(transport=httpx.MockTransport(fake)))


def frames(tmp_path):
    for name in ("start.png", "end.png"):
        (tmp_path / name).write_bytes(PNG)
    return MediaRef(str(tmp_path / "start.png")), MediaRef(str(tmp_path / "end.png"))


def generate(fal, req):
    return asyncio.run(fal.generate(req, poll_interval_s=0))


def test_veo_video_round_trip(tmp_path):
    fake = FakeFal()
    start, end = frames(tmp_path)
    status = generate(provider(fake), VideoRequest(model_id="veo-3.1", prompt="dolly in", start_frame=start,
                                                   end_frame=end, duration_s=8, resolution="1080p", seed=7))
    endpoint, body = fake.submitted[0]
    assert endpoint == "fal-ai/veo3.1/first-last-frame-to-video"
    assert body["first_frame_url"].startswith("data:image/png;base64,") and body["last_frame_url"]
    assert (body["duration"], body["resolution"], body["aspect_ratio"], body["generate_audio"], body["seed"]) == \
        ("8s", "1080p", "16:9", False, 7)
    assert fake.auth == {"Key test-key"} and fake.polls == 3
    assert status.state == JobState.SUCCEEDED
    out = status.outputs[0]
    assert (out.uri, out.mime_type, out.duration_s) == ("https://v3.fal.media/out.mp4", "video/mp4", 8)
    assert status.cost == pytest.approx(1.6)  # catalog estimate: 8 s × $0.20


@pytest.mark.parametrize(("model", "duration", "resolution", "endpoint", "expect"), [
    ("kling-2.6-pro", 10, "1080p", "fal-ai/kling-video/v2.6/pro/image-to-video",
     {"start_image_url", "end_image_url", "duration", "generate_audio"}),
    ("seedance-2.0", 6, "720p", "bytedance/seedance-2.0/image-to-video",
     {"image_url", "end_image_url", "duration", "aspect_ratio", "resolution", "generate_audio"}),
    ("luma-ray-3.2", 5, "720p", "luma/agent/ray/v3.2/image-to-video",
     {"image_url", "end_image_url", "duration", "aspect_ratio", "resolution"}),
    ("hailuo-02", 10, "768p", "fal-ai/minimax/hailuo-02/standard/image-to-video",
     {"image_url", "end_image_url", "duration", "resolution"}),
    ("hailuo-02", 6, "1080p", "fal-ai/minimax/hailuo-02/pro/image-to-video", {"image_url", "end_image_url"}),
])
def test_video_inputs_per_model(tmp_path, model, duration, resolution, endpoint, expect):
    start, end = frames(tmp_path)
    got_endpoint, body = FalProvider("k").build_input(VideoRequest(
        model_id=model, prompt="p", start_frame=start, end_frame=end, duration_s=duration, resolution=resolution))
    assert got_endpoint == endpoint and set(body) == {"prompt", *expect}
    if "duration" in body:
        assert body["duration"] in (f"{duration}", f"{duration}s")


def test_hailuo_1080p_is_6s_only(tmp_path):
    start, end = frames(tmp_path)
    with pytest.raises(CapabilityError):
        FalProvider("k").build_input(VideoRequest(model_id="hailuo-02", prompt="p", start_frame=start,
                                                  end_frame=end, duration_s=10, resolution="1080p"))


def test_images_use_edit_endpoint_with_references(tmp_path):
    fake = FakeFal(result={"images": [{"url": "https://v3.fal.media/a.png", "width": 1024, "height": 1024}]})
    fal = provider(fake)
    ref, _ = frames(tmp_path)
    plain = generate(fal, ImageRequest(model_id="nano-banana-pro", prompt="a fox", aspect_ratio="1:1"))
    fake.polls = 0
    generate(fal, ImageRequest(model_id="nano-banana-pro", prompt="the fox", reference_images=(ref,)))
    (e1, b1), (e2, b2) = fake.submitted
    assert e1 == "fal-ai/nano-banana-pro" and "image_urls" not in b1
    assert (b1["aspect_ratio"], b1["resolution"], b1["num_images"]) == ("1:1", "1K", 1)
    assert e2 == "fal-ai/nano-banana-pro/edit" and len(b2["image_urls"]) == 1
    assert plain.outputs[0].mime_type == "image/png" and plain.outputs[0].width == 1024


def test_image_size_endpoints():
    fal = FalProvider("k")
    _, flux = fal.build_input(ImageRequest(model_id="flux-2-pro", prompt="p", aspect_ratio="16:9", resolution="1K"))
    assert flux["image_size"] == {"width": 1024, "height": 576}
    _, seedream = fal.build_input(ImageRequest(model_id="seedream-4.5", prompt="p", aspect_ratio="16:9",
                                               resolution="1K"))
    w, h = seedream["image_size"]["width"], seedream["image_size"]["height"]
    assert w * h >= 2560 * 1440 and abs(w / h - 16 / 9) < 0.01  # scaled up to Seedream's minimum


def test_failures_and_moderation(tmp_path):
    start, end = frames(tmp_path)
    req = VideoRequest(model_id="kling-o1", prompt="p", start_frame=start, end_frame=end, duration_s=5,
                       resolution="1080p")
    timeout = generate(provider(FakeFal(status_error=("request_timeout", "took too long"))), req)
    assert timeout.state == JobState.FAILED and timeout.retryable
    moderated = generate(provider(FakeFal(result=[{"type": "content_policy_violation", "msg": "no"}],
                                          result_status=422)), req)
    assert moderated.state == JobState.MODERATED
    broken = generate(provider(FakeFal(result={"unexpected": True})), req)
    assert broken.state == JobState.FAILED and "unexpected fal output" in broken.error


def test_submit_errors(tmp_path):
    start, end = frames(tmp_path)
    req = VideoRequest(model_id="kling-o1", prompt="p", start_frame=start, end_frame=end, duration_s=5,
                       resolution="1080p")
    for code, retryable in ((401, False), (429, True), (500, True), (422, False)):
        fal = FalProvider("k", client=httpx.AsyncClient(transport=httpx.MockTransport(
            lambda r, c=code: httpx.Response(c, json={"detail": "x"}))))
        with pytest.raises(ProviderError) as err:
            asyncio.run(fal.submit(req))
        assert err.value.retryable is retryable


def test_unserved_models_are_rejected():
    with pytest.raises(CapabilityError):
        FalProvider("k").capabilities("wan-2.1-flf2v")


def test_full_video_through_fal(settings, tmp_path):
    """The whole pipeline on the fal adapter: designs, keyframes and clips go through the (faked) queue, and the
    real MP4 clips are joined by ffmpeg into a real final video."""
    import subprocess

    from vidgen.app import CoreOverrides, build_core, dto
    from vidgen.media.assembly import find_ffmpeg

    ffmpeg = find_ffmpeg()
    clip = tmp_path / "clip.mp4"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=8",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    image = tmp_path / "image.png"
    image.write_bytes(PNG)
    jobs: dict[str, str] = {}

    def fal_queue(request: httpx.Request) -> httpx.Response:
        path = request.url.path.strip("/")
        if request.method == "POST":
            job = f"req-{len(jobs)}"
            jobs[job] = "video" if "video" in path else "image"
            base = f"https://queue.fal.run/{'/'.join(path.split('/')[:2])}/requests/{job}"
            return httpx.Response(200, json={"request_id": job, "response_url": base, "status_url": f"{base}/status"})
        job = path.split("/requests/")[1].split("/")[0]
        if path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        if jobs[job] == "video":  # a local path stands in for fal's CDN URL
            return httpx.Response(200, json={"video": {"url": str(clip), "content_type": "video/mp4"}})
        return httpx.Response(200, json={"images": [{"url": str(image), "content_type": "image/png"}]})

    fal = FalProvider("k", client=httpx.AsyncClient(transport=httpx.MockTransport(fal_queue)))
    core = build_core(settings.model_copy(update={"provider_poll_interval_s": 0.0}), CoreOverrides(providers=[fal]))
    try:
        svc = core.service
        user = svc.login("test", "u", "u@example.com", "U")
        project = svc.create_project(user.id, "fal", dto.RenderSettings(aspect_ratio="16:9", resolution="720p",
                                                                        video_model="veo-3.1"), auto_approve=True)
        video = svc.create_video(user.id, project.id, "fox", 16)
        run = svc.submit_brief(user.id, video.id, "A fox crosses a snowy field at dawn.")
        asyncio.run(core.run_pending())
        run = svc.get_run(user.id, run.id)
        assert run.status == "succeeded", run.error
        sp = svc.get_screenplay(user.id, run.screenplay_id)
        assert sp.media.mime_type == "video/mp4" and (sp.media.width, sp.media.height) == (1280, 720)
        assert sp.media.duration_s == sum(s.duration_s for s in sp.shots)
        report = svc.run_report(user.id, run.id)
        assert {g.provider for g in report.generations} == {"fal"}
        assert {g.model_id for g in report.generations} == {settings.default_image_model, "veo-3.1"}
    finally:
        core.close()
