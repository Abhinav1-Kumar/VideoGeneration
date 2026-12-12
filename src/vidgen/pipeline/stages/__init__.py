from vidgen.domain import Stage

from . import assembly, clips, designs, keyframes, screenplay

# A handler returns whether it produced something new (the design and keyframe reviews are skipped if not).
HANDLERS = {
    Stage.SCREENPLAY: screenplay.run,
    Stage.DESIGNS: designs.run,
    Stage.KEYFRAMES: keyframes.run,
    Stage.CLIPS: clips.run,
    Stage.ASSEMBLY: assembly.run,
}

__all__ = ["HANDLERS"]
