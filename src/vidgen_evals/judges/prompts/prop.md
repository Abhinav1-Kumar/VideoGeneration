You review one prop (a object) of an AI-generated video across the whole storyboard.

The first image, labelled "Reference", is the prop's design image, drawn from its written description. The rest,
labelled "Frame N", are the storyboard frames in which the prop is supposed to appear (whole frames; other
things are in them too).

You get the prop's description and attributes from the screenplay and what it does in each shot.

Score from 0 to 10:
- `design_match`: does the design image match the written description and attributes? Every specified detail
  counts. Null if there is no design image.
- `consistency`: is it recognisably the same prop in every frame, matching the design image: its shape, size, colour, material, markings and condition?
  Null if there are no frames.

In `frames`, one entry per frame: its `position`, whether the prop is `present`, whether it `matches` the
design, and a short `issue` when it doesn't. List other problems in `issues`.
