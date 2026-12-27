# Finish in CapCut

When you want to change something TripShots has no control for, hand the reel to CapCut on your computer. TripShots
writes a real CapCut project: the timeline opens with every shot, title and sound as its own piece, and you carry on
from there.

```bash
tripshots capcut reels/NAME.plan.json          # a new project on CapCut's home screen
```

In the app: open the reel, **Post**, then **Make a CapCut project**. Agents use the MCP tool `capcut_project`.

**Before the first time:** install CapCut for desktop, open it, make a small project with any clip in it, and quit.
TripShots copies the settings of your CapCut version from that project (never its content); without them a newer
CapCut may refuse the project. **Quit CapCut before each export**: it only looks for new projects when it starts.

Your other CapCut projects are never changed. Exporting twice makes a second project, `NAME (2)`.

## What you can change

| In CapCut | How it arrives |
|---|---|
| Shots | One clip per shot with its whole picture and about a second of spare footage at both ends, so you can trim, slip and reframe |
| Crop, pans, zooms, beat punches | Position and scale keyframes on the clip |
| Speed | A constant speed is CapCut's own speed setting |
| Transitions | CapCut's closest one, centred on the same cut |
| Words | Texts you can retype, with the font file, size, colour and place |
| Song | The whole song, starting where the reel starts it |
| Sound effects, ambience | A track each |
| A clip's own sound | In the clip, turned down to zero |
| Pictures on top, route map, stamp, grid, letterbox bars, darker edges | A clip or see-through picture on a layer above |

**Colours** are in the clips, so the reel looks right when it opens and CapCut's adjustments go on top. To grade it
yourself, add `--colour filmed` (in the app: **Leave out the colours**): the clips arrive as filmed, with log and HDR
footage made normal.

**Lettering:** `--text-as image` brings the titles as pictures with TripShots' exact look instead. They can be moved
and resized but not retyped.

## What arrives as a finished clip

CapCut has no counterpart for some of what TripShots draws: split screens, page layouts, title-sequence scenes,
backdrop swaps, photo walls, clone trails, colour pop, flash zooms, freeze-frames, pop-out photos and shot effects.
A shot that uses one arrives as a finished clip: you can trim and move it, but not take the effect apart. Speed ramps
and reversed shots have their speed in the clip too.

Text animations, titles behind the skyline, film grain, the colour split and the beat bulge are not
carried over. The export lists what this means for your reel, shot by shot.

## Good to know

- The project holds copies of its media, so it's a few hundred megabytes for a long reel, and it opens without the
  drive your footage is on.
- CapCut has no official import, and its project format is not documented. TripShots follows what CapCut's own
  projects look like. **This has not been checked in every CapCut version**, and an update can change it: compare the
  project with the reel's mp4 before posting. Sizes of the words are the most likely to be a little off.
- `tripshots capcut --status` says whether CapCut's projects folder was found and which version wrote it. Keep your
  projects elsewhere? `--drafts FOLDER` or `TRIPSHOTS_CAPCUT_DRAFTS`.
- Using Instagram's Edits instead? See [Finish in Edits](edits.md). DaVinci Resolve, Premiere or Final Cut:
  [Finish in a real editor](making-reels.md#finish-in-a-real-editor).
