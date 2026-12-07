import argparse
import colorsys
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

#parse through data to create images for the user to preview
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("mesh", type=Path)
parser.add_argument("groups", type=Path)
parser.add_argument("png", type=Path)
args = parser.parse_args()
names = json.loads(args.groups.read_text())
with np.load(args.mesh) as data:
    triangles = data["v"][data["f"]]
    g = data["g"]
if g.min() < 0 or g.max() >= len(names):
    parser.error("Assign each face a group listed in the groups file.")

#get colors from Numpy array
colors = np.array([colorsys.hsv_to_rgb((i * .618 + .09) % 1, .56, .82) for i in range(len(names))]) * 255
centres = triangles.mean(axis=1)
low, high = triangles[:,:,2].min(), triangles[:,:,2].max()
cut = low + .75 * (high-low)

#create images for an exterior, interior (plan below a certain z)
im = Image.new("RGB", (1440, 650 + 36 * len(names)), "#faf9f5")
draw = ImageDraw.Draw(im)
font = ImageFont.load_default(size=21)
for x, heading, direction, mask in [
    (0, "Exterior overview", [1, -1.5, .8], np.ones(len(g), dtype=bool)),
    (720, f"Plan below z = {cut:.2f} m (face centres)", [0, 0, 1], centres[:,2] <= cut)
]:
    #create text with a polygon of the room generated via numpy
    draw.text((x+20, 18), heading, fill="black", font=font)
    if not mask.any():
        continue
    look = np.array(direction, dtype=float)
    look /= np.linalg.norm(look)
    right = np.array([-look[1], look[0], 0]) if look[2] < 1 else np.array([1., 0., 0.])
    right /= np.linalg.norm(right)
    basis = np.stack([right, -np.cross(look, right)], axis=1)
    ids = np.flatnonzero(mask)
    pts = triangles[ids] @ basis
    lo, hi = pts.min((0,1)), pts.max((0,1))
    scale = np.min([680, 500] / np.maximum(hi-lo, 1e-9))
    pts = ((pts - (hi+lo)/2) * scale + [x+360, 315]).astype(int)
    for j in np.argsort(centres[ids] @ look):
        draw.polygon([tuple(p) for p in pts[j]], fill=tuple(colors[g[ids[j]]].astype(int)))
for i, name in enumerate(names):
    y = 600 + 36*i
    draw.rectangle((20,y,45,y+23), fill=tuple(colors[i].astype(int)))
    draw.text((57,y), name, fill="black", font=font)
args.png.parent.mkdir(parents=True, exist_ok=True)
im.save(args.png)
