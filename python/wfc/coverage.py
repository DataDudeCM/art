"""Which neighbour combinations does a tile set have no tile for?

A gap is a combination of neighbours that no tile fits. A set with no gaps can never
get stuck. A set with gaps usually doesn't get stuck either: when a cell is decided,
the solver narrows its neighbours straight away, so it steers around gaps, and the
gaps decide which patterns can appear (no dead-end tile, no dead ends). Boards do
restart when the set has a rule that reaches further than one cell (e.g. road: every
road must branch), which no local check can see. So read the gaps as "tiles I could
add, and what leaving them out does", and use --seeds to measure restarts.

  python coverage.py                        every set: how many combinations are missing
  python coverage.py plumbing               one set: the missing combinations, as tiles to paint
  python coverage.py plumbing --seeds 20    plus how often 20x20 boards restart or fail
  python coverage.py mondrian --match edge --tol 0.15

How it works: a neighbour on one side narrows a cell to the tiles that may sit next
to it (its "demand"). For every combination of demands on 2, 3 or 4 sides, it checks
that some tile meets them all. Combinations the board can never produce are skipped:
the top and left neighbours of a cell also touch the cell diagonally between them,
so they only meet if some tile fits there. (Three- and four-side checks use that
test pair by pair, so they can include a few combinations that never arise.)

Works under any --match rule. With edge codes (strings, the default) a gap is shown
as the edges the missing tile needs, read clockwise like tileset.json, with "-" for
a side left free; rotations of the same tile are listed once.
"""

import argparse
import json
from itertools import combinations, product

from solver import Solver
from tileset import OPPOSITE, TileSet, available, rotate_edges
from view import add_match_args, parse_size

SIDES = ("top", "right", "bottom", "left")
ADJACENT = {(0, 1), (1, 2), (2, 3), (0, 3)}  # side pairs that share a diagonal cell
MAX_COMBOS = 3_000_000  # skip a tier rather than run for minutes


def demands(ts):
    """Per side d: {mask: example variant}. mask = the tiles allowed in a cell whose
    neighbour on side d is that variant."""
    out = []
    for d in range(4):
        seen = {}
        for j in range(len(ts)):
            seen.setdefault(ts.compat[j][OPPOSITE[d]], j)
        out.append(seen)
    return out


def pair_arises(ts, a, ja, b, jb):
    """Can neighbours ja (side a) and jb (side b) of one cell coexist? For adjacent sides
    they share a diagonal cell, which needs a tile that fits both."""
    if (a, b) not in ADJACENT:
        return True  # opposite sides share no cell
    # Diagonal cell X: ja is on one of X's sides, jb on another. Work out which.
    # e.g. top (0) + right (1): X is top-right; ja (top neighbour) is to X's left, jb below X.
    side_of_x = {0: {1: 3, 3: 1}, 2: {1: 3, 3: 1}, 1: {0: 2, 2: 0}, 3: {0: 2, 2: 0}}
    xa = side_of_x[a][b]  # ja sits on side xa of X
    xb = side_of_x[b][a]
    allowed = ts.compat[ja][OPPOSITE[xa]] & ts.compat[jb][OPPOSITE[xb]]
    return allowed != 0


def label(ts, d, j):
    """What a cell needs on side d when its neighbour there is variant j."""
    v = ts.variants[j]
    if "strings" in ts.match:
        return v.edges[OPPOSITE[d]][::-1]
    return f"next to {v.file} r{v.rotation}"


def canonical(sides, rotates):
    """Smallest rotation of a 4-tuple of labels (None = free), so rotations list once."""
    if not rotates:
        return tuple(sides)
    key = lambda t: tuple("" if s is None else s for s in t)
    return min((rotate_edges(sides, k) for k in range(4)), key=key)


def check(ts, max_combos=MAX_COMBOS):
    """Returns {n_sides: (missing, possible, gaps or None)}; gaps is a set of 4-tuples."""
    dem = demands(ts)
    strings = "strings" in ts.match
    spec = json.loads((ts.dir / "tileset.json").read_text(encoding="utf-8"))
    rotates = strings and all(t.get("rotate", True) for t in spec["tiles"])
    result = {}
    for n in (2, 3, 4):
        missing = possible = 0
        gaps = set()
        size = sum(len(dem[s[0]]) * len(dem[s[1]]) * (len(dem[s[2]]) if n > 2 else 1) *
                   (len(dem[s[3]]) if n > 3 else 1) for s in combinations(range(4), n))
        if size > max_combos:
            result[n] = None
            continue
        for sides in combinations(range(4), n):
            for picks in product(*(dem[s].items() for s in sides)):
                pairs_ok = all(pair_arises(ts, sides[p], picks[p][1], sides[q], picks[q][1])
                               for p, q in combinations(range(n), 2))
                if not pairs_ok:
                    continue
                possible += 1
                mask = -1
                for m, _ in picks:
                    mask &= m
                if mask == 0:
                    missing += 1
                    t = [None] * 4
                    for s, (_, j) in zip(sides, picks):
                        t[s] = label(ts, s, j)
                    gaps.add(canonical(t, rotates))
        result[n] = (missing, possible, gaps)
    return result


def minimal(gaps_by_n):
    """Drop gaps that only exist because a smaller gap inside them does: if no tile has
    top X + left Y, every 3- and 4-side gap containing that pair is the same problem."""
    small = []
    out = {}
    for n in (2, 3, 4):
        if gaps_by_n.get(n) is None:
            continue
        keep = []
        for g in sorted(gaps_by_n[n][2], key=lambda t: tuple(s or "" for s in t)):
            rots = [rotate_edges(g, k) for k in range(4)]
            if any(all(s is None or r[i] == s for i, s in enumerate(sm)) for sm in small for r in rots):
                continue
            keep.append(g)
        out[n] = keep
        small += keep
    return out


def stuck_rate(ts, size, seeds, max_attempts):
    attempts, failed = [], 0
    for seed in range(seeds):
        s = Solver(ts, *size, seed=seed, max_attempts=max_attempts)
        try:
            s.solve()
            attempts.append(s.attempt + 1)
        except RuntimeError:
            failed += 1
    return attempts, failed


def pct(m, p):
    return f"{m}/{p} ({m / p:.0%})" if p else "-"


def report_one(ts, args):
    res = check(ts)
    print(f"{ts.name}: {len(ts)} variants, match {'+'.join(ts.match)}"
          + (f" --tol {ts.tol:g}" if ts.match != ["strings"] else ""))
    dem = demands(ts)
    print("  kinds of neighbour per side:", ", ".join(f"{SIDES[d]} {len(dem[d])}" for d in range(4)))
    for n in (2, 3, 4):
        r = res[n]
        print(f"  {n} sides decided: " + ("too many combinations, skipped" if r is None else
                                          f"{pct(r[0], r[1])} combinations have no tile"))
    for warning in ts.lint():
        print("  warning:", warning)

    mins = minimal(res)
    total = sum(len(v) for v in mins.values())
    if total:
        print(f"\n  tiles that would close the gaps ({total}; a gap inside a bigger one is listed once).")
        print("  Gaps limit which patterns appear; they rarely stop a board (--seeds measures that).")
        print("  " + "  ".join(f"{s:>{max(6, ts.edge_length)}}" for s in SIDES))
        shown = 0
        for n in (2, 3, 4):
            for g in mins.get(n, []):
                if shown == args.show:
                    print(f"  ... {total - shown} more (--show N)")
                    break
                print("  " + "  ".join(f"{s or '-':>{max(6, ts.edge_length)}}" for s in g))
                shown += 1
            else:
                continue
            break
        if "strings" not in ts.match:
            print("  (without edge codes, each side names a neighbour the missing tile must fit)")
    else:
        print("\n  complete: every combination that can arise has a tile, so boards never get stuck.")

    if args.seeds:
        att, failed = stuck_rate(ts, args.size, args.seeds, args.max_attempts)
        w, h = args.size
        first = sum(a == 1 for a in att)
        print(f"\n  {args.seeds} boards of {w}x{h}: {first} solved first try, "
              f"{failed} failed after {args.max_attempts} attempts"
              + (f", attempts {min(att)}-{max(att)} (mean {sum(att) / len(att):.1f})" if att else ""))


def report_all(args):
    print(f"{'tile set':22} {'variants':>8}  {'2 sides':>14}  {'3 sides':>14}  {'4 sides':>16}")
    for name in available():
        ts = TileSet(name, match=args.match, tol=args.tol, bg=args.bg, sections=args.sections)
        res = check(ts)
        cells = ["skipped" if r is None else pct(r[0], r[1]) for r in (res[2], res[3], res[4])]
        print(f"{name:22} {len(ts):8}  {cells[0]:>14}  {cells[1]:>14}  {cells[2]:>16}")
    print("\nMissing / possible neighbour combinations. 0 everywhere = boards can never get stuck;")
    print("gaps mostly limit which patterns appear (add --seeds to one set to measure restarts).")
    print("python coverage.py <set> lists the tiles that would close the gaps.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tileset", nargs="?", help="name of a folder in common/tilesets/ (default: all)")
    ap.add_argument("--show", type=int, default=30, help="most gaps to list (default 30)")
    ap.add_argument("--seeds", type=int, default=0, help="also solve this many boards and count restarts")
    ap.add_argument("--size", type=parse_size, default=(20, 20), metavar="WxH", help="board for --seeds (default 20x20)")
    ap.add_argument("--max-attempts", type=int, default=100, help="attempts before a board counts as failed")
    ap.add_argument("--bg", help="background for brightness rules on transparent tiles")
    add_match_args(ap)
    args = ap.parse_args()
    if args.tileset:
        report_one(TileSet(args.tileset, match=args.match, tol=args.tol, bg=args.bg, sections=args.sections), args)
    else:
        report_all(args)


if __name__ == "__main__":
    main()
