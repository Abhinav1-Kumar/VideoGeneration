from .base import Agent, AgentOutputError, AgentRunner, checksum
from .keyframe_director import KeyframeDirectorAgent
from .motion_director import MotionDirectorAgent
from .screenplay_editor import ScreenplayEditorAgent
from .screenwriter import ScreenwriterAgent, snap_duration


class Agents:
    """The four agents of the pipeline."""

    def __init__(self) -> None:
        self.screenwriter = ScreenwriterAgent()
        self.screenplay_editor = ScreenplayEditorAgent()
        self.keyframe_director = KeyframeDirectorAgent()
        self.motion_director = MotionDirectorAgent()

    def all(self) -> list[Agent]:
        return [self.screenwriter, self.screenplay_editor, self.keyframe_director, self.motion_director]


__all__ = [
    "Agent", "AgentOutputError", "AgentRunner", "Agents", "KeyframeDirectorAgent", "MotionDirectorAgent",
    "ScreenplayEditorAgent", "ScreenwriterAgent", "checksum", "snap_duration",
]
