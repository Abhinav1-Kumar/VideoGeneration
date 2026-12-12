# Image and Video Providers

Researched December 2026. **Specs and prices below come mostly from third-party aggregators and blogs, which often disagree.** Treat them as a starting point and verify against each vendor's official docs before integrating. They are encoded as data in `src/vidgen/providers/catalog.py`, never hard-coded into logic.

## Video models

| Model | Durations | Resolution | Start frame | End frame | Ref images | Native audio | ~Price | Notes |
|---|---|---|---|---|---|---|---|---|
| **Google Veo 3.1** (Gemini API / Vertex) | 4, 6, 8 s | 720p, 1080p | ✅ | ✅ (loose guide; tighter on 4s) | ✅ (up to 3) | ✅ | ~$0.40/s std; Fast and Lite tiers cheaper | Paid tier only. Last frame is a soft constraint. |
| **Kling 3.0** | 3–15 s | up to 1080p | ✅ | ✅ | Unclear: references may be on the separate O1/Omni endpoint | ✅ | ~$0.08–0.17/s | Multi-prompt "timed beats" inside one clip. |
| **Kling O1** | 5, 10 s | 1080p | ✅ (required) | ✅ (required) | up to 7 | — | ~$0.11/s | Built for first+last frame. |
| **Kling 2.6 Pro** | 5, 10 s | 1080p | ✅ | ✅ | — | ✅ | ~$0.07/s (no audio) | **End frame and audio can't be combined.** |
| **ByteDance Seedance 2.0** | 4–15 s | 480p, 720p, 1080p | ✅ | ✅ | up to 9 | ✅ | ~$0.18–0.23/s @720p | Per Replicate, **reference images can't be combined with first/last frames**. |
| **Runway Gen-4.5** | 2–10 s | 720p | ✅ | Unclear (some hosts say first frame only) | — | — | ~$0.12/s | 16:9 and 9:16. |
| **Luma Ray 3.2** | 5 s (10 s with multi-keyframes) | 540p–1080p | ✅ | ✅ | — | — | — | **Up to 16 keyframes at chosen frame indices.** Interesting for mid-shot control later. |
| **MiniMax Hailuo-02** | 6 s (768p/1080p), 10 s (768p) | 768p, 1080p | ✅ | ✅ | — | — | ~$0.56 / 10 s | First+last frame is documented for 02. Hailuo 2.3 appears to be first-frame only. |
| **Wan 2.1 FLF2V** (open weights, Apache 2.0) | ~5 s | 480p, 720p | ✅ | ✅ | — | — | self-host GPU cost | Self-hostable. Prompts work best in Chinese. |
| ~~OpenAI Sora 2~~ | | | | | | | | One source reports the API was shut down in September 2026. Not catalogued. |

## Image models (references and keyframes)

| Model | Max ref images | Output | ~Price | Notes |
|---|---|---|---|---|
| **Google Nano Banana Pro** (Gemini 3 Pro Image) | up to 14 (reported) | 1K / 2K / 4K, many aspect ratios incl. 16:9, 9:16, 21:9 | ~$0.13–0.42 per image (varies by resolution and host) | Strong character consistency. The Gemini API docs now also list Nano Banana 2 / 2.1 (Flash) as cheaper options. |
| **Black Forest Labs FLUX.2** (pro/flex/max) | up to 8–10 (by variant) | up to 4 MP | ~$0.03–0.07 per MP (input refs also billed) | Priced per megapixel. Shrink reference images before sending them. |
| **ByteDance Seedream 4.5 / 5.0** | up to 10 | up to 4K | ~$0.04–0.08 per image | |
| **OpenAI GPT Image 2** | multiple input images (edit) | — | token-priced | OpenAI's docs note recurring-character consistency as a limitation. |
| **Ideogram** | up to 5 | — | — | Good at text in images. |

## Aggregators (one integration, many models)

**fal.ai** and **Replicate** host most of the above (Veo, Kling, Seedance, Luma, Hailuo, Wan, FLUX, Nano Banana, Seedream) behind one auth and one queue/webhook pattern. **Recommendation:** implement one aggregator adapter first (`FalProvider`) to reach every model, and add direct vendor adapters later only where price, rate limits or features justify it.

## The fal adapter (implemented)

`src/vidgen/providers/adapters/fal.py`, enabled with `VIDGEN_PROVIDER_BACKEND=fal` and `FAL_KEY`. Endpoints and
input fields were read from each endpoint's fal page (`https://fal.ai/models/<endpoint>/llms.txt`) in December 2026:

| Our model | fal endpoint | Notes |
|---|---|---|
| veo-3.1 / veo-3.1-fast | `fal-ai/veo3.1[/fast]/first-last-frame-to-video` | `first_frame_url`, `last_frame_url`, duration `"8s"`; $0.20/$0.10 per s (audio $0.40/$0.15) |
| kling-3.0 | `fal-ai/kling-video/v3/pro/image-to-video` | `start_image_url`, `end_image_url`, duration `"5"`; output follows the start frame |
| kling-o1 | `fal-ai/kling-video/o1/image-to-video` | no audio, aspect ratio or resolution fields |
| kling-2.6-pro | `fal-ai/kling-video/v2.6/pro/image-to-video` | `generate_audio` defaults to true on fal, so we always send it |
| seedance-2.0 | `bytedance/seedance-2.0/image-to-video` | `image_url`, `end_image_url`; ~$0.30/s at 720p |
| luma-ray-3.2 | `luma/agent/ray/v3.2/image-to-video` | 5 s only with an end frame; price per resolution |
| hailuo-02 | `fal-ai/minimax/hailuo-02/standard/…` (768p), `…/pro/…` (1080p, 6 s) | |
| nano-banana-pro / -2 | `fal-ai/nano-banana-pro[/edit]`, `fal-ai/nano-banana-2[/edit]` | `/edit` with `image_urls` when there are references |
| flux-2-pro / -flex | `fal-ai/flux-2-pro[/edit]`, `fal-ai/flux-2-flex[/edit]` | `image_size: {width, height}` |
| seedream-4.5 | `fal-ai/bytedance/seedream/v4.5/text-to-image`, `…/edit` | at least 2560×1440 pixels: smaller sizes are scaled up |

Not served: Runway Gen-4.5 (not on fal), Wan 2.1 FLF2V (its fal page could not be confirmed).
Input images go inline as base64 data URIs (fal accepts them wherever a URL is expected). fal returns no price,
so costs are estimates from the catalog. Tested against a fake fal queue only; the first live run is the real test.

## Implications for our design
- End-frame support is **not universal**, and on some models it is "loose". Today we assume every chosen model has an end frame (the catalog marks `supports_end_frame`, and selection filters on it). Making the end frame optional later is a catalog filter change, not an entity change.
- **Allowed durations differ per model** (Veo 4/6/8, Kling 5/10, Seedance 4–15). The screenwriter must plan `ShotVersion.duration_s` from the selected model's `durations_s`.
- **Feature conflicts exist** (end frame plus audio on Kling 2.6, references plus frames on Seedance). They are modelled as capability flags (`audio_with_end_frame`, `refs_with_frames`) and checked in `validate()`.
- Native audio needs no new entities: a `generate_audio` flag in RenderSettings and `has_audio` on MediaFile. The assembly code must carry the audio streams through.

## Sources
- [Introducing Veo 3.1 and new creative capabilities in the Gemini API (Google)](https://developers.googleblog.com/en/introducing-veo-3-1-and-new-creative-capabilities-in-the-gemini-api/)
- [Veo 3.1 developer guide (DEV Community)](https://dev.to/akaranjkar08/veo-31-developer-guide-timestamp-prompting-multi-shot-video-and-full-api-june-2026-3l5i)
- [Google Veo 3 pricing 2026 (WaveSpeed)](https://wavespeed.ai/blog/cost-and-billing/google-veo-3-pricing/)
- [fal: Veo 3.1 first-last-frame-to-video](https://fal.ai/models/fal-ai/veo3.1/first-last-frame-to-video)
- [Kling 3.0 API reference (Krea)](https://www.krea.ai/docs/api-reference/video/kling-30.md)
- [Kling 3.0 guide (Apiframe)](https://apiframe.ai/guides/kling-3-0-guide)
- [Kling 3.0 on fal](https://fal.ai/kling-3)
- [Kling O1 image-to-video (fal docs)](https://fal.ai/docs/model-api-reference/video-generation-api/kling-video-o1-image-to-video.md)
- [Kling 2.6 Pro image-to-video (WaveSpeed docs)](https://wavespeed.ai/docs/docs-api/kwaivgi/kwaivgi-kling-v2.6-pro-image-to-video)
- [Seedance 2.0 on Replicate](https://replicate.com/bytedance/seedance-2.0/versions/4631ca9b77b48db08836df4527a436455c4eddff6b25dbc12e541f262aaab774/api)
- [Seedance 2.0 quickstart (Together)](https://docs.together.ai/docs/seedance2.0-quickstart)
- [Seedance 2.0 variants (Artlist)](https://help.artlist.io/hc/en-us/articles/35245474706333-Seedance-2-0)
- [Runway Gen-4.5 (OpenRouter)](https://openrouter.ai/runway/gen-4.5)
- [Runway Gen-4.5 (Runware docs)](https://runware.ai/docs/models/runway-gen-4-5.md)
- [Runway API pricing](https://docs.dev.runwayml.com/guides/pricing/)
- [Luma Ray 3.2 announcement](https://lumalabs.ai/news/introducing-ray-3-2)
- [Luma Ray 3.2 on fal](https://fal.ai/models/luma/agent/ray/v3.2/image-to-video/api)
- [MiniMax first & last frame video API](https://platform.minimax.io/docs/api-reference/video-generation-fl2v)
- [Wan2.1 FLF2V 14B 720P (Hugging Face)](https://huggingface.co/Wan-AI/Wan2.1-FLF2V-14B-720P)
- [Wan FLF2V (WaveSpeed docs)](https://wavespeed.ai/docs-api/wan-flf2v)
- [AI video generators compared 2026 (techietory)](https://techietory.com/best-ai-video-generators-2026/)
- [AI video API pricing 2026 (DevTk.AI)](https://devtk.ai/en/blog/ai-video-generation-pricing-2026/)
- [Gemini 3 Pro Image / Nano Banana Pro (Google Cloud docs)](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/models/gemini/3-pro-image)
- [Nano Banana image generation (Gemini API docs)](https://ai.google.dev/gemini-api/docs/image-generation)
- [Best image generation APIs (Mage)](https://www.mage.space/blog/best-image-generation-apis)
- [FLUX.2 Pro (OpenRouter)](https://openrouter.ai/black-forest-labs/flux.2-pro)
- [FLUX.2 on fal](https://fal.ai/flux-2)
- [BFL pricing docs](https://docs.bfl.ai/quick_start/pricing)
- [OpenAI API pricing](https://developers.openai.com/api/docs/pricing)
- [Best AI image generators for consistent characters (Ideogram)](https://ideogram.ai/blog/best-ai-image-generators-consistent-characters/)
