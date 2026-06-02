# bambupost

Turn an **OpenSCAD** model into a ready-to-slice **Bambu Studio** `.3mf`
**project** — not a "this is not a Bambu file, geometry only" import — and
optionally paint a recessed/embossed feature (engraved text, a logo) as a
**second filament colour**, with no hand painting.

## Why

OpenSCAD's own `.3mf` export is just a mesh. Bambu Studio only treats a file as
a *project* when it also carries its settings bundle:

```
project_settings.config   # printer + filament profiles
model_settings.config     # objects / parts / plate
3D/Objects/object_1.model # the mesh (with optional per-triangle paint_color)
3D/3dmodel.model          # build + component wiring
_rels/, [Content_Types].xml, ...
```

So Bambu nags about a foreign mesh and drops your setup on save. `bambupost`
injects fresh OpenSCAD geometry into a Bambu `.3mf` you saved once (the
**template**) and keeps that whole bundle — the result opens as a real project.

A flat face can't be two colours, so the second colour comes from a **recessed
or raised feature** in the model. `bambupost` finds that feature's faces (they
sit just inside the chosen outward surface) and tags them with a Bambu
`paint_color`, which maps to **filament 2**.

## Install

```
# needs: python3, numpy, and OpenSCAD on PATH (or set OPENSCAD=/path/to/openscad)
pip install numpy
```

## Make a template (once)

Open any model in Bambu Studio, choose your **printer and two filaments**, then
**Save As** `.3mf`. That saved file is your `TEMPLATE` — its print settings get
reused for every run.

## Use

```
python3 bambu_post.py MODEL.scad TEMPLATE.3mf OUT.3mf \
    --part print --axis x --side max --recess-band 1.0 \
    --body-color '#FFFFFF' --text-color '#000000'
```

Open `OUT.3mf` in Bambu — it loads as a project with the feature already on
filament 2. Re-run after any edit to the `.scad`.

### Options

| flag | default | meaning |
|------|---------|---------|
| `--part` | `print` | value for `-D part="..."` passed to OpenSCAD (`""` = none) |
| `--axis` | `x` | the outward axis of the feature's face (`x`/`y`/`z`) |
| `--side` | `max` | which end of that axis the face is on (`max`/`min`) |
| `--recess-band` | `1.0` | depth band (mm) counted as feature; set ≥ your recess/emboss depth |
| `--paint-code` | `8` | Bambu `paint_color` code (filament 2 = `8`) |
| `--body-color` | `#FFFFFF` | filament 1 hex |
| `--text-color` | `#000000` | filament 2 hex |
| `--name` | output stem | object name shown in Bambu |
| `--plate-center` | `165,160` | bed centre `x,y` to drop the part on |

## How feature detection works

The model's outer surface on the chosen axis/side is the extreme coordinate
(e.g. `max(x)`). A recess dips a fraction below it. A triangle is tagged as
"feature" when its innermost vertex on that axis lands in
`(surface − recess_band, surface − 0.1)` — i.e. inside the skin but not on the
flat surrounding surface. So model your text/logo as a recess (or emboss with
`--side`/sign flipped) a few tenths of a mm deep and keep it on one outer face.

## Notes & limits

- **One feature, one second colour.** It paints a single recessed region as
  filament 2; it is not a general multi-material painter.
- **Geometry-aligned recess.** Detection is a depth band on one axis, so the
  feature must live on a single outward face (not wrapped around a curve).
- **Stale thumbnails.** The template's plate previews are dropped; Bambu
  regenerates them on save.
- **Plate position.** Defaults to the template's bed centre; pass
  `--plate-center` if your origin differs.
- Inspired by the `.3mf` post-processing approach in a sibling Skadis project.

## License

MIT
