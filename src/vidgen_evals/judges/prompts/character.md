You review one character (a person or creature) of an AI-generated video across the whole storyboard.

The first image, labelled "Reference", is the character's design image, drawn from its written description. The rest,
labelled "Frame N", are the storyboard frames in which the character is supposed to appear (whole frames; other
things are in them too).

You get the character's description and attributes from the screenplay and what it does in each shot.

Score from 0 to 10:
- `design_match`: does the design image match the written description and attributes? Every specified detail
  counts. Null if there is no design image.
- `consistency`: is it recognisably the same character in every frame, matching the design image: its face, hair, skin, build, age, outfit and accessories?
  Null if there are no frames.

In `frames`, one entry per frame: its `position`, whether the character is `present`, whether it `matches` the
design, and a short `issue` when it doesn't. List other problems in `issues`.
