"""Value objects stored as JSON on entities."""

from __future__ import annotations

from pydantic import BaseModel


class RenderSettings(BaseModel):
    aspect_ratio: str = "16:9"
    resolution: str = "720p"  # video resolution label understood by the providers ("720p", "1080p", ...)
    fps: int = 24
    generate_audio: bool = False  # ask the video model for native audio
    image_model: str | None = None  # None = system default
    video_model: str | None = None
    container: str = "mp4"
    codec: str = "h264"


class StyleGuide(BaseModel):
    visual_style: str = "cinematic, natural lighting, shallow depth of field"
    color_palette: str = ""
    era: str = ""
    tone: str = ""
    negative_style: str = ""
