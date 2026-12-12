"""LLM judges: the main quality signal of the eval framework. One judge, with its own prompt in prompts/, per
entity of the screenplay:
- screenplay: faithful to the request, every shot's sections complete, detailed enough to generate from (text);
- shot: each shot's start and end frames show it as written, with its characters, props and location (images);
- keyframe: each frame against its description and the designs, then the storyboard for consistency (images);
- character / prop / location: each design image against its description, and the same in every frame (images).
"""

from .base import Production, prompt_checksums
from .panel import JUDGES, LEVELS, JudgePanel

__all__ = ["JUDGES", "LEVELS", "JudgePanel", "Production", "prompt_checksums"]
