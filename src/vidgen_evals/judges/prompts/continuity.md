You review the full storyboard of one AI-generated video: every keyframe in order. Frame i ends shot i and starts
shot i+1 (the first frame only starts shot 1, the last only ends the final shot). A video model animates each
shot between its two frames, so the frames must read as one consistent film.

The images are the frames in order, each labelled. You also get the shot list.

Score from 0 to 10:
- `style_consistency`: one visual style throughout (rendering, palette, lens look, grain).
- `lighting_consistency`: lighting and time of day only change where the story says so.
- `character_consistency`: every recurring character, prop and location keeps its identity across frames.
- `setting_continuity`: positions, spatial layout and props carry over between consecutive frames, so each shot
  can be animated as one continuous move.

List each break in `breaks`: the frame `position` where it appears and a short `issue`. `summary`: one paragraph.
