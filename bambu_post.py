#!/usr/bin/env python3
"""
bambu_post.py - wrap an OpenSCAD model into a ready-to-slice Bambu Studio .3mf
PROJECT (instead of a "this is not a Bambu file, geometry only" import), and
optionally paint a recessed/embossed feature as a second filament colour with
no hand painting.

Why: OpenSCAD's own .3mf export is just geometry, so Bambu Studio loads it as a
foreign mesh and forgets it on save. Bambu only treats a file as a project when
it carries its settings bundle (project_settings.config, model_settings.config,
the split object model, rels, ...). This tool injects fresh geometry into a
Bambu .3mf you saved once (the TEMPLATE) and keeps all of that bundle, so the
result opens as a real project.

Colour: a flat surface can't be two colours, so colour comes from a recessed
(or raised) feature in the model - e.g. engraved text or a logo. This tool
finds the faces of that feature (they sit just inside the chosen outward face)
and tags them with a Bambu `paint_color`, which maps to filament 2.

Pipeline
  1. Render the model to STL with `openscad -D part="<part>"`.
  2. Detect the feature faces: on the chosen axis/side, a triangle is "feature"
     if its extreme vertex lies in a thin band just inside the outer surface.
  3. Emit one object whose feature triangles carry paint_color; everything else
     is the base colour (filament 1).
  4. Repackage using the TEMPLATE for all print settings; set filament 1/2
     colours. Open in Bambu - it's a project, feature already on filament 2.

Usage
  python3 bambu_post.py MODEL.scad TEMPLATE.3mf OUT.3mf \\
      [--part print] [--axis x] [--side max] [--recess-band 1.0] \\
      [--body-color '#FFFFFF'] [--text-color '#000000'] [--name NAME]

Make a TEMPLATE once: open any .3mf/STL in Bambu, pick your printer + 2
filaments, Save As .3mf. That saved file is the template.

Requires: python3, numpy, and `openscad` on PATH (or the OPENSCAD env var).
"""
import argparse, json, os, re, struct, subprocess, sys, uuid, zipfile, tempfile
import numpy as np

OPENSCAD = os.environ.get("OPENSCAD", "openscad")
AXES = {"x": 0, "y": 1, "z": 2}


def log(*a): print("[bambu_post]", *a, file=sys.stderr)


# ---- geometry I/O ---------------------------------------------------------- #
def render_stl(scad, part, out):
    cmd = [OPENSCAD, "--export-format", "binstl", "-o", out, scad]
    if part:
        cmd[1:1] = ["-D", f'part="{part}"']
    subprocess.run(cmd, check=True, stderr=subprocess.DEVNULL)


def read_stl(path):
    """Return indexed (verts Nx3, tris Mx3). Handles binary or ASCII STL."""
    with open(path, "rb") as f:
        head = f.read(5); f.seek(0)
        ascii_ = head == b"solid" and b"facet" in f.read(512)
    return _read_ascii(path) if ascii_ else _read_binary(path)


def _read_binary(path):
    with open(path, "rb") as f:
        f.read(80)
        n = struct.unpack("<I", f.read(4))[0]
        tv = np.zeros((n, 3, 3))
        for i in range(n):
            f.read(12)                                   # normal
            tv[i] = np.array(struct.unpack("<9f", f.read(36))).reshape(3, 3)
            f.read(2)                                    # attribute bytes
    return _index(tv)


def _read_ascii(path):
    tv = np.array([[float(a), float(b), float(c)] for a, b, c in re.findall(
        r'vertex\s+([-0-9.eE]+)\s+([-0-9.eE]+)\s+([-0-9.eE]+)',
        open(path).read())]).reshape(-1, 3, 3)
    return _index(tv)


def _index(tv):
    uniq, inv = np.unique(np.round(tv.reshape(-1, 3), 5), axis=0, return_inverse=True)
    tris = inv.reshape(-1, 3)
    good = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    return uniq, tris[good]


def detect_feature(verts, tris, axis, side, band):
    """Boolean per triangle: faces of a recessed feature on the outer surface."""
    ax = AXES[axis]
    coord = verts[tris][:, :, ax]
    if side == "max":
        face = verts[:, ax].max()
        metric = coord.min(axis=1)            # triangle's innermost vertex
        return (metric > face - band) & (metric < face - 0.1)
    face = verts[:, ax].min()
    metric = coord.max(axis=1)
    return (metric < face + band) & (metric > face + 0.1)


# ---- XML emit -------------------------------------------------------------- #
def fmt(x):
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def mesh_xml(verts, tris, paint, code):
    vx = "\n".join(f'     <vertex x="{fmt(a)}" y="{fmt(b)}" z="{fmt(c)}"/>' for a, b, c in verts)
    tx = "\n".join(
        f'     <triangle v1="{t[0]}" v2="{t[1]}" v3="{t[2]}"'
        + (f' paint_color="{code}"' if paint[i] else "") + "/>"
        for i, t in enumerate(tris))
    return f"   <mesh>\n    <vertices>\n{vx}\n    </vertices>\n    <triangles>\n{tx}\n    </triangles>\n   </mesh>"


def uid(seed): return str(uuid.uuid5(uuid.NAMESPACE_DNS, "bambu_post-" + seed))


def set_filament_colours(cfg_bytes, c1, c2):
    cfg = json.loads(cfg_bytes)
    for key in ("filament_colour", "default_filament_colour"):
        if isinstance(cfg.get(key), list) and len(cfg[key]) >= 2:
            cfg[key][0], cfg[key][1] = c1, c2
    return json.dumps(cfg, indent=4).encode()


NS = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
      'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
      'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
      'requiredextensions="p"')


def object_model(verts, tris, paint, code):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}>\n'
            f' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
            f'  <object id="1" p:UUID="{uid("1")}" type="model">\n'
            f'{mesh_xml(verts, tris, paint, code)}\n  </object>\n </resources>\n</model>\n')


def model_3d(cx, cy, minz, plate):
    tx, ty, tz = plate[0] - cx, plate[1] - cy, -minz
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" {NS}>\n'
            f' <metadata name="Application">bambu_post.py</metadata>\n'
            f' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
            f'  <object id="2" p:UUID="{uid("obj2")}" type="model">\n   <components>\n'
            f'    <component p:path="/3D/Objects/object_1.model" objectid="1"'
            f' p:UUID="{uid("c1")}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n'
            f'   </components>\n  </object>\n </resources>\n'
            f' <build p:UUID="{uid("build")}">\n  <item objectid="2" p:UUID="{uid("item")}"'
            f' transform="1 0 0 0 1 0 0 0 1 {fmt(tx)} {fmt(ty)} {fmt(tz)}" printable="1"/>\n'
            f' </build>\n</model>\n')


def settings_config(nfaces, name):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n'
            f'  <object id="2">\n    <metadata key="name" value="{name}"/>\n'
            f'    <metadata key="extruder" value="1"/>\n'
            f'    <part id="1" subtype="normal_part">\n'
            f'      <metadata key="name" value="{name}"/>\n'
            f'      <metadata key="matrix" value="1 0 0 0 1 0 0 0 1 0 0 0 0 0 0 1"/>\n'
            f'      <metadata key="extruder" value="1"/>\n'
            f'      <mesh_stat face_count="{nfaces}" edges_fixed="0" degenerate_facets="0"'
            f' facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n    </part>\n  </object>\n'
            '  <plate>\n    <metadata key="plater_id" value="1"/>\n'
            '    <metadata key="filament_maps" value="1 2"/>\n'
            '    <model_instance>\n      <metadata key="object_id" value="2"/>\n'
            '      <metadata key="instance_id" value="0"/>\n    </model_instance>\n  </plate>\n'
            '</config>\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scad", help="OpenSCAD model")
    ap.add_argument("template", help="a .3mf you saved from Bambu (settings template)")
    ap.add_argument("out", help="output .3mf project")
    ap.add_argument("--part", default="print", help='-D part="..." passed to openscad ("" = none)')
    ap.add_argument("--axis", default="x", choices=list(AXES), help="outward axis of the feature face")
    ap.add_argument("--side", default="max", choices=["max", "min"], help="which end of that axis")
    ap.add_argument("--recess-band", type=float, default=1.0,
                    help="feature depth band (>= the model's recess/emboss depth)")
    ap.add_argument("--paint-code", default="8", help='Bambu paint_color code (filament 2 = "8")')
    ap.add_argument("--body-color", default="#FFFFFF", help="filament 1 hex")
    ap.add_argument("--text-color", default="#000000", help="filament 2 hex")
    ap.add_argument("--name", default=None, help="object name (default: output stem)")
    ap.add_argument("--plate-center", default="165,160", help="bed centre 'x,y' mm")
    a = ap.parse_args()
    name = a.name or os.path.splitext(os.path.basename(a.out))[0]
    plate = tuple(float(v) for v in a.plate_center.split(","))

    with tempfile.TemporaryDirectory() as td:
        stl = os.path.join(td, "m.stl")
        log(f"rendering {os.path.basename(a.scad)} (part={a.part or 'none'}) ...")
        render_stl(a.scad, a.part, stl)
        verts, tris = read_stl(stl)
    log(f"{len(tris)} triangles")

    paint = detect_feature(verts, tris, a.axis, a.side, a.recess_band)
    log(f"painted {int(paint.sum())} feature faces -> filament 2")

    cx = (verts[:, 0].min() + verts[:, 0].max()) / 2
    cy = (verts[:, 1].min() + verts[:, 1].max()) / 2
    minz = verts[:, 2].min()

    zf = zipfile.ZipFile(a.template)
    new = {
        "3D/Objects/object_1.model": object_model(verts, tris, paint, a.paint_code).encode(),
        "3D/3dmodel.model": model_3d(cx, cy, minz, plate).encode(),
        "Metadata/model_settings.config": settings_config(len(tris), name).encode(),
        "Metadata/project_settings.config":
            set_filament_colours(zf.read("Metadata/project_settings.config"),
                                 a.body_color, a.text_color),
    }
    log(f"filament 1 = {a.body_color}, filament 2 = {a.text_color}")
    skip = {"Metadata/plate_1.png", "Metadata/plate_1_small.png",
            "Metadata/plate_no_light_1.png", "Metadata/top_1.png", "Metadata/pick_1.png"}
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as out:
        for it in zf.infolist():
            if it.filename in new:
                out.writestr(it.filename, new.pop(it.filename))
            elif it.filename not in skip:
                out.writestr(it, zf.read(it.filename))
        for fn, data in new.items():
            out.writestr(fn, data)
    log(f"wrote {a.out}")


if __name__ == "__main__":
    main()
