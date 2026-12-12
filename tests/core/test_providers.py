import asyncio
import json
import struct
import tempfile
import unittest
from pathlib import Path

from vidgen.providers import (
    CapabilityError,
    ImageRequest,
    JobState,
    MediaKind,
    MediaRef,
    MockProvider,
    ProviderRegistry,
    VideoRequest,
)
from vidgen.providers.adapters.fal import FalProvider
from vidgen.providers.adapters.vendors import GoogleProvider


def run(coro):
    return asyncio.run(coro)


def png_size(path: str) -> tuple[int, int]:
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


class MockProviderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mock = MockProvider(self.tmp.name, use_ffmpeg=False)

    def tearDown(self):
        self.tmp.cleanup()

    def _frames(self):
        frames = []
        for prompt in ("start frame", "end frame"):
            img = ImageRequest(model_id="nano-banana-2", prompt=prompt, resolution="1K", aspect_ratio="16:9")
            frames.append(MediaRef(run(self.mock.generate(img, poll_interval_s=0)).outputs[0].uri))
        return frames

    def test_image_has_requested_size_and_is_deterministic(self):
        req = ImageRequest(model_id="nano-banana-pro", prompt="Maya, front view", resolution="1K", aspect_ratio="16:9")
        a = run(self.mock.generate(req, poll_interval_s=0))
        b = run(self.mock.generate(req, poll_interval_s=0))
        self.assertEqual(a.state, JobState.SUCCEEDED)
        self.assertEqual(len(a.outputs), 1)
        self.assertEqual(png_size(a.outputs[0].uri), (1024, 576))
        self.assertEqual(Path(a.outputs[0].uri).read_bytes(), Path(b.outputs[0].uri).read_bytes())
        self.assertAlmostEqual(a.cost, 0.15)

    def test_video_stub_without_ffmpeg(self):
        start, end = self._frames()
        req = VideoRequest(model_id="veo-3.1", prompt="slow dolly in", start_frame=start, end_frame=end, duration_s=8, resolution="1080p")
        status = run(self.mock.generate(req, poll_interval_s=0))
        out = status.outputs[0]
        self.assertEqual((out.width, out.height, out.duration_s), (1920, 1080, 8.0))
        self.assertEqual(json.loads(Path(out.uri).read_text())["prompt"], "slow dolly in")
        self.assertAlmostEqual(status.cost, 1.6)  # 8 s × $0.20 (no audio)

    def test_rejects_duration_the_model_cannot_do(self):
        start, end = self._frames()
        req = VideoRequest(model_id="veo-3.1", prompt="x", start_frame=start, end_frame=end, duration_s=5)
        with self.assertRaises(CapabilityError):
            run(self.mock.submit(req))

    def test_end_frame_required_by_default(self):
        start, _ = self._frames()
        req = VideoRequest(model_id="kling-3.0", prompt="x", start_frame=start, end_frame=None, duration_s=5)
        with self.assertRaisesRegex(CapabilityError, "end frame is required"):
            run(self.mock.submit(req))

    def test_feature_conflicts(self):
        start, end = self._frames()
        refs = (start,)
        with self.assertRaisesRegex(CapabilityError, "reference images"):
            run(self.mock.submit(VideoRequest(model_id="seedance-2.0", prompt="x", start_frame=start, end_frame=end,
                                              duration_s=5, reference_images=refs)))
        with self.assertRaisesRegex(CapabilityError, "audio when an end frame"):
            run(self.mock.submit(VideoRequest(model_id="kling-2.6-pro", prompt="x", start_frame=start, end_frame=end,
                                              duration_s=5, resolution="1080p", generate_audio=True)))

    def test_latency_and_failures(self):
        slow = MockProvider(self.tmp.name, latency_s=60, use_ffmpeg=False)
        job = run(slow.submit(ImageRequest(model_id="flux-2-pro", prompt="x")))
        self.assertEqual(run(slow.get_status(job)).state, JobState.RUNNING)

        flaky = MockProvider(self.tmp.name, failure_rate=1.0, use_ffmpeg=False)
        status = run(flaky.generate(ImageRequest(model_id="flux-2-pro", prompt="x"), poll_interval_s=0))
        self.assertEqual(status.state, JobState.FAILED)
        self.assertTrue(status.retryable)


class RegistryTest(unittest.TestCase):
    def test_routing_and_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ProviderRegistry()
            registry.register(GoogleProvider(api_key="unused"))
            registry.register(MockProvider(tmp, use_ffmpeg=False))  # later registration wins: everything to mock
            self.assertEqual(registry.provider_for("veo-3.1").name, "mock")

            # 8s at 1080p with an end frame
            ids = [m.model_id for m in registry.find_models(MediaKind.VIDEO, duration_s=8, resolution="1080p")]
            self.assertIn("veo-3.1", ids)
            self.assertIn("kling-3.0", ids)
            self.assertNotIn("runway-gen-4.5", ids)  # no end frame
            self.assertNotIn("kling-o1", ids)  # 5/10s only

            audio_ids = [m.model_id for m in registry.find_models(MediaKind.VIDEO, duration_s=5, needs_audio=True)]
            self.assertNotIn("kling-2.6-pro", audio_ids)  # audio + end frame not allowed

            refs = registry.find_models(MediaKind.IMAGE, min_reference_images=10)
            self.assertEqual({m.model_id for m in refs}, {"nano-banana-pro", "nano-banana-2", "seedream-4.5"})

    def test_fal_only_serves_known_endpoints(self):
        fal = FalProvider(api_key="unused")
        self.assertIn("veo-3.1", {m.model_id for m in fal.models})
        self.assertIn("seedance-2.0", {m.model_id for m in fal.models})
        self.assertNotIn("wan-2.1-flf2v", {m.model_id for m in fal.models})  # fal page not confirmed
        self.assertNotIn("runway-gen-4.5", {m.model_id for m in fal.models})


if __name__ == "__main__":
    unittest.main()
