"""Photoshop templates for painting tiles: guides at every third of each edge section, and
optionally a hidden group of mask layers to Ctrl+click as selections.

    python psd_templates.py 3                -> templates/tile-360-3-sections-masks.psd
    python psd_templates.py 3 --plain        -> templates/tile-360-3-sections.psd (guides only)
    python psd_templates.py 2 --size 480     -> templates/tile-480-2-sections-masks.psd

Each side has 3 x SECTIONS positions, one edge-code letter each. Positions are numbered the way
edge codes read, clockwise around the tile: Top left->right, Right top->bottom,
Bottom right->left, Left bottom->top.

Mask groups: stubs (position to the centre line), quarter-circle arcs joining neighbouring sides,
wedges (side to centre), and the 20% edge bands that brightness matching reads. To add a shape,
write a function returning a boolean array over (xx, yy) and add a group in build().

Mask layers need real layer transparency, which psd-tools writes only in an RGBA document
(in RGB it turns the alpha into a layer mask, and Ctrl+click would select the whole tile).
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image
from psd_tools import PSDImage
from psd_tools.psd.image_resources import GridGuidesInfo, ImageResource

HERE = Path(__file__).parent
SS = 4                   # supersampling, for anti-aliased curves
COLOUR = (230, 40, 90)   # how a mask looks if its layer is turned on
SIDES = ["Top", "Right", "Bottom", "Left"]


class Tile:
    def __init__(self, size, sections):
        self.S, self.N = size, 3 * sections
        self.W = size // self.N
        self.yy, self.xx = (np.mgrid[0:size * SS, 0:size * SS] + 0.5) / SS  # pixel-centre coords

    def image(self, inside):
        """Boolean array at supersampled resolution -> RGBA layer image with anti-aliased alpha."""
        S = self.S
        alpha = inside.reshape(S, SS, S, SS).mean(axis=(1, 3))
        rgba = np.zeros((S, S, 4), np.uint8)
        rgba[..., :3] = COLOUR
        rgba[..., 3] = np.round(alpha * 255).astype(np.uint8)
        return Image.fromarray(rgba, "RGBA")

    def span(self, side, i):
        """[lo, hi) in pixels along the side for position i (1..N)."""
        if side in ("Top", "Right"):
            return self.W * (i - 1), self.W * i
        return self.S - self.W * i, self.S - self.W * (i - 1)

    def stub(self, side, i):
        xx, yy, h = self.xx, self.yy, self.S / 2
        lo, hi = self.span(side, i)
        along = (xx >= lo) & (xx < hi) if side in ("Top", "Bottom") else (yy >= lo) & (yy < hi)
        depth = {"Top": yy < h, "Bottom": yy >= h, "Left": xx < h, "Right": xx >= h}[side]
        return along & depth

    def corners(self):
        """corner name -> (corner point, (side, position of arc k), (side, position of arc k))."""
        S, N = self.S, self.N
        return {
            "top-left": ((0, 0), ("Top", lambda k: k), ("Left", lambda k: N + 1 - k)),
            "top-right": ((S, 0), ("Top", lambda k: N + 1 - k), ("Right", lambda k: k)),
            "bottom-right": ((S, S), ("Right", lambda k: N + 1 - k), ("Bottom", lambda k: k)),
            "bottom-left": ((0, S), ("Bottom", lambda k: N + 1 - k), ("Left", lambda k: k)),
        }

    def arc(self, corner, k):
        """Quarter ring around a corner, one position wide, k-th position out from the corner."""
        cx, cy = self.corners()[corner][0]
        r = np.hypot(self.xx - cx, self.yy - cy)
        return (r >= self.W * (k - 1)) & (r < self.W * k)

    def wedge(self, side):
        dx, dy = self.xx - self.S / 2, self.yy - self.S / 2
        return {"Top": dy <= -abs(dx), "Bottom": dy >= abs(dx),
                "Left": dx <= -abs(dy), "Right": dx >= abs(dy)}[side]

    def band(self, side, frac=0.2):
        d, S, xx, yy = self.S * frac, self.S, self.xx, self.yy
        return {"Top": yy < d, "Bottom": yy >= S - d, "Left": xx < d, "Right": xx >= S - d}[side]


def guides(size, n_positions):
    """Grid-and-guides resource: vertical and horizontal guides at every position boundary."""
    step = size // n_positions
    at = range(0, size + 1, step)
    data = [(p * 32, 0) for p in at] + [(p * 32, 1) for p in at]  # 1/32 px; 0 vertical, 1 horizontal
    return ImageResource(key=1032, data=GridGuidesInfo(version=1, horizontal=576, vertical=576, data=data))


def build(size, sections, plain):
    t = Tile(size, sections)
    if plain:
        psd = PSDImage.new("RGB", (size, size), color=(255, 255, 255))
    else:
        psd = PSDImage.new("RGBA", (size, size), color=(255, 255, 255, 255))
        psd.create_pixel_layer(Image.new("RGBA", (size, size), (255, 255, 255, 255)), name="White")
        psd.create_pixel_layer(Image.new("RGBA", (size, size), (0, 0, 0, 0)), name="Paint")
        groups = []

        # Layers are listed bottom to top, so each group is built in reverse to read 1..N
        # from the top of the Layers panel.
        def group(name, items):
            layers = [psd.create_pixel_layer(t.image(mask), name=n) for n, mask in items]
            groups.append(psd.create_group(layers, name=name, open_folder=False))

        group("Edge bands 20%", [(f"{s} band", t.band(s)) for s in reversed(SIDES)])
        group("Wedges", [(f"{s} wedge", t.wedge(s)) for s in reversed(SIDES)])
        for corner, (_, (sa, fa), (sb, fb)) in reversed(t.corners().items()):
            group(f"Arcs {corner}", [(f"{sa} {fa(k)} + {sb} {fb(k)}", t.arc(corner, k))
                                     for k in range(t.N, 0, -1)])
        for s in reversed(SIDES):
            group(f"Stubs {s}", [(f"{s} {i}", t.stub(s, i)) for i in range(t.N, 0, -1)])

        psd.create_group(groups, name="Masks (Ctrl+click a thumbnail)", open_folder=True)
        for g in groups:
            for layer in g:
                layer.visible = False

    psd.image_resources[1032] = guides(size, t.N)
    return psd


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sections", type=int, help="sections per side; each is split into thirds")
    ap.add_argument("--size", type=int, default=360, help="tile size in px (default 360)")
    ap.add_argument("--plain", action="store_true", help="guides only, no mask layers")
    ap.add_argument("--out", type=Path, help="output file (default: templates/tile-SIZE-N-sections[-masks].psd)")
    a = ap.parse_args()
    if a.size % (3 * a.sections):
        ap.error(f"--size {a.size} doesn't split into {3 * a.sections} whole-pixel positions")
    name = f"tile-{a.size}-{a.sections}-section{'s' if a.sections > 1 else ''}{'' if a.plain else '-masks'}.psd"
    out = a.out or HERE / "templates" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    build(a.size, a.sections, a.plain).save(out)
    print(out)


if __name__ == "__main__":
    main()
