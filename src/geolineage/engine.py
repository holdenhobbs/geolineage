"""The calculation itself. Needs only numpy, pandas, scipy and shapely, so ArcGIS Pro can run it too."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import pandas as pd
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

LABELS = ("unchanged", "renumbered", "reshaped", "unsure", "split", "merged", "redrawn", "new", "retired")
CORE = 0.5             # a main link needs one shape to lie at least this much inside the other
MIN_SHARE = 0.001      # overlaps smaller than this share of both shapes are left out of the links
MAX_HIDDEN = 0.10      # "unsure" if map error could hide a change bigger than this share of the shape
IDENTICAL = 1 - 1e-9   # overlap (IoU) above which two shapes are the same shape
NOISE_FACTOR = 2.0     # a difference must be this many times the layer's typical difference to count as real
BLIND_FACTOR = 2.0     # map error on the other sides dilutes a real change by about this much
TIE = 1e-4             # stored coordinates are rounded, so shares this close to the limit are ties
MIN_PAIRS = 30         # fewest matched pairs needed to measure a layer's own error
THREADS = min(6, os.cpu_count() or 1)


@dataclass
class Tolerance:
    """How much two drawings of the same boundary normally differ, in CRS units."""
    value: float                 # differences thicker than this count as real
    typical: float               # the layer's typical (median) difference
    pairs: int                   # matched pairs it was measured from
    source: str                  # "auto", "user" or "too few pairs"
    shift: tuple = (0.0, 0.0)    # whole-layer offset removed before comparing


@dataclass
class Result:
    """One value per input record, plus the old-to-new links by row number."""
    old: pd.DataFrame
    new: pd.DataFrame
    links: pd.DataFrame
    tolerance: Tolerance


COLUMNS = ("lineage", "lineage_group", "hidden_pct")     # added to each layer


def _run(fn, n):
    """Call fn(index_array) over shuffled chunks in threads (GEOS releases the GIL)."""
    if n == 0:
        return
    chunks = np.array_split(np.random.default_rng(0).permutation(n), min(64, n))
    with ThreadPoolExecutor(THREADS) as ex:
        list(ex.map(fn, chunks))


def _clean(geoms):
    """Repair shapes, drop Z values, and keep only the polygon part of anything repaired into a mixture."""
    g = shapely.make_valid(shapely.force_2d(np.asarray(geoms, dtype=object)))
    for k in np.flatnonzero(shapely.get_type_id(g) == 7):
        parts = shapely.get_parts(g[k])
        g[k] = shapely.union_all(parts[shapely.get_dimensions(parts) == 2])
    return g


def _footprints(geoms):
    """Collapse records drawn on exactly the same shape (condo units). Returns shapes and record->shape index."""
    key = pd.Series(shapely.to_wkb(shapely.normalize(geoms)))
    code, _ = pd.factorize(key)
    first = np.unique(code, return_index=True)[1]
    return geoms[first], code


def _overlaps(a, b):
    i, j = shapely.STRtree(b).query(a, predicate="intersects")
    area = np.empty(len(i))

    def work(s):
        area[s] = shapely.area(shapely.intersection(a[i[s]], b[j[s]]))

    _run(work, len(i))
    ao, an = shapely.area(a), shapely.area(b)
    p = pd.DataFrame({"i": i, "j": j, "area": area})
    p = p[p["area"] > 0].reset_index(drop=True)
    p["share_old"] = p["area"] / ao[p.i]
    p["share_new"] = p["area"] / an[p.j]
    p["iou"] = p["area"] / (ao[p.i] + an[p.j] - p["area"])
    return p


def _group(p, n_old, n_new):
    """Mark main links and give every shape a group number."""
    main = np.maximum(p.share_old, p.share_new) >= CORE - TIE      # an exact half counts, whatever the rounding
    # Identical shapes are settled first, so lots stacked on top of them can't pull them into a group.
    twin = p.iou > IDENTICAL
    main &= twin | ~(p.i.isin(p.i[twin]) | p.j.isin(p.j[twin]))
    p["main"], p["twin"] = main, twin
    m, n = p[main], n_old + n_new
    _, g = connected_components(coo_matrix((np.ones(len(m)), (m.i, m.j + n_old)), shape=(n, n)), directed=False)
    p["pair"] = main & (np.bincount(g[:n_old], minlength=n)[g[p.i]] == 1) & (np.bincount(g[n_old:], minlength=n)[g[p.i]] == 1)
    return g


def _link(a, b, ca, cb):
    """Overlaps and groups, after folding together stacked shapes that differ only by stray vertices or rounding."""
    p = _overlaps(a, b)
    twins = p[p.iou > IDENTICAL]
    n = len(a) + len(b)
    comp = connected_components(coo_matrix((np.ones(len(twins)), (twins.i, twins.j + len(a))), shape=(n, n)), directed=False)[1]
    first = lambda c: pd.Series(np.arange(len(c))).groupby(c).transform("min").values
    fa, fb = first(comp[:len(a)]), first(comp[len(a):])
    p = p[(fa[p.i] == p.i) & (fb[p.j] == p.j)].reset_index(drop=True)
    return p, _group(p, len(a), len(b)), fa[ca], fb[cb]


def _thickness(a, b):
    """Area-weighted thickness of the mismatch between matched shapes.

    Redrawing the same line leaves thin slivers; moving a boundary leaves a thick strip.
    """
    out = np.zeros(len(a))

    def work(s):
        for k in s:
            parts = shapely.get_parts(shapely.symmetric_difference(a[k], b[k]))
            area, length = shapely.area(parts), shapely.length(parts)
            ok = (area > 0) & (length > 0)
            if ok.any():
                out[k] = (area[ok] * (2 * area[ok] / length[ok])).sum() / area[ok].sum()

    _run(work, len(a))
    return out


def _link_stacks(twins, ro, rn):
    """Link records drawn on the same shape in both versions.

    Units that kept their ID link only to themselves. The rest link to each other, or to the
    whole stack if the other side has nothing left over. Avoids units x units rows for condos.
    """
    o, n = twins.merge(ro, on="i"), twins[["i", "j"]].merge(rn, on="j")
    key = lambda d: pd.MultiIndex.from_frame(d[["i", "j", "id"]])
    o["kept"], n["kept"] = key(o).isin(key(n)), key(n).isin(key(o))
    left = lambda d: (~d.kept).groupby([d.i, d.j]).transform("any")
    o["left"], n["left"] = left(o), left(n)
    cols = ["i", "j", "new_row"]
    same = o[o.kept].merge(n.loc[n.kept, [*cols, "id"]], on=["i", "j", "id"])
    both = o[~o.kept].merge(n.loc[~n.kept, cols], on=["i", "j"])
    gone = o[~o.kept].merge(n.loc[~n.left, cols], on=["i", "j"])
    added = o[~o.left].merge(n.loc[~n.kept, cols], on=["i", "j"])
    return pd.concat([same, both, gone, added]).drop(columns=["id", "kept", "left"])


def _short_side(geoms):
    """Short side of the tightest rectangle around each shape: narrow lots hide changes most easily."""
    box = shapely.oriented_envelope(geoms)
    out = np.zeros(len(geoms))
    for k, r in enumerate(box):
        c = shapely.get_coordinates(r)
        if len(c) >= 4:
            out[k] = min(np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1])))
    return out


def clean_ids(values, side):
    """IDs as text. 12, 12.0 and " 12 " are the same ID; a missing ID never matches anything."""
    out = []
    for k, v in enumerate(values):
        if v is None or v is pd.NA or v is pd.NaT or (isinstance(v, (float, np.floating)) and np.isnan(v)):
            out.append(f"\0missing {side} {k}")
        elif isinstance(v, (float, np.floating)) and float(v).is_integer():
            out.append(str(int(v)))
        else:
            out.append(str(v).strip())
    return np.array(out, dtype=object)


def run(old_geoms, new_geoms, old_ids=None, new_ids=None, *, tolerance="auto", min_change=0.01) -> Result:
    """Compare two arrays of shapely polygons in the same projected coordinates. See ``geolineage.compare``."""
    if tolerance != "auto" and not (isinstance(tolerance, (int, float)) and tolerance >= 0):
        raise ValueError("tolerance must be 'auto' or a number that is zero or more")
    if not 0 <= min_change < 1:
        raise ValueError("min_change must be a share from 0 to 1, such as 0.01 for 1%")
    has_ids = old_ids is not None and new_ids is not None
    io, ino = (clean_ids(old_ids, "old"), clean_ids(new_ids, "new")) if has_ids else (None, None)
    a, ca = _footprints(_clean(old_geoms))
    b, cb = _footprints(_clean(new_geoms))

    p, g, ca, cb = _link(a, b, ca, cb)

    # A layer-wide offset would look like a change to every polygon: measure it, remove it, link again.
    # If anything is drawn in exactly the same place in both versions, the layer as a whole did not move.
    shift = np.zeros(2)
    q = p[p["pair"]]
    if len(q) >= MIN_PAIRS and not p.twin.any():
        d = shapely.get_coordinates(shapely.centroid(b[q.j])) - shapely.get_coordinates(shapely.centroid(a[q.i]))
        mid = np.median(d, axis=0)
        spread = 1.4826 * np.median(np.abs(d - mid), axis=0)
        if np.hypot(*mid) > np.hypot(*spread):
            shift = mid
            b = shapely.set_coordinates(b.copy(), shapely.get_coordinates(b) - shift)
            p, g, ca, cb = _link(a, b, ca, cb)

    q = p[p["pair"] & ~p.twin]
    thick = _thickness(a[q.i], b[q.j])
    # If most matched shapes are identical, the layer was not redrawn: what differs was edited on purpose.
    pairs, same = int(p["pair"].sum()), int((p["pair"] & p.twin).sum())
    typical = float(np.median(thick)) if len(q) and same <= pairs / 2 else 0.0
    if tolerance != "auto":
        tol = Tolerance(float(tolerance), typical, pairs, "user", tuple(float(v) for v in shift))
    elif pairs >= MIN_PAIRS:
        tol = Tolerance(NOISE_FACTOR * typical, typical, pairs, "auto", tuple(float(v) for v in shift))
    else:
        tol = Tolerance(0.0, typical, pairs, "too few pairs", tuple(float(v) for v in shift))

    # label every group
    n = len(a) + len(b)
    so, sn = np.bincount(g[:len(a)], minlength=n), np.bincount(g[len(a):], minlength=n)
    lab = np.full(n, "redrawn", dtype=object)
    lab[(so == 1) & (sn > 1)] = "split"
    lab[(so > 1) & (sn == 1)] = "merged"
    lab[so == 0], lab[sn == 0] = "new", "retired"
    lab[g[p.i[p["pair"]]]] = "same"
    blind = np.full(n, np.nan)
    width = _short_side(a[q.i])
    small = (1 - q.iou.values) < min_change
    with np.errstate(divide="ignore", invalid="ignore"):
        hidden = BLIND_FACTOR * tol.value / width
    call = np.where(small, "same", np.where(thick > tol.value, "reshaped", np.where(hidden > MAX_HIDDEN, "unsure", "same")))
    lab[g[q.i]] = call
    blind[g[q.i]] = hidden

    fo, fn = lab[g[:len(a)]][ca], lab[g[len(a):]][cb]
    if has_ids:
        ko, kn = pd.MultiIndex.from_arrays([g[:len(a)][ca], io]), pd.MultiIndex.from_arrays([g[len(a):][cb], ino])
        fo = np.where(fo == "same", np.where(ko.isin(kn), "unchanged", "renumbered"), fo)
        fn = np.where(fn == "same", np.where(kn.isin(ko), "unchanged", "renumbered"), fn)
    fo, fn = np.where(fo == "same", "unchanged", fo), np.where(fn == "same", "unchanged", fn)

    old, new = (pd.DataFrame({"lineage": label, "lineage_group": grp, "hidden_pct": 100 * blind[grp]})
                for label, grp in ((fo, g[:len(a)][ca]), (fn, g[len(a):][cb])))

    # crosswalk, one row per old record x new record
    keep = p[(p.share_old >= MIN_SHARE) | (p.share_new >= MIN_SHARE)]
    ro = pd.DataFrame({"i": ca, "old_row": np.arange(len(ca))})
    rn = pd.DataFrame({"j": cb, "new_row": np.arange(len(cb))})
    keep = keep[["i", "j", "share_old", "share_new", "main", "twin"]]
    if has_ids:
        links = pd.concat([keep[~keep.twin].merge(ro, on="i").merge(rn, on="j"), _link_stacks(keep[keep.twin], ro.assign(id=io), rn.assign(id=ino))])
    else:
        links = keep.merge(ro, on="i").merge(rn, on="j")
    # How many records share the shape at the other end of each link, so values can be divided among them.
    links["stack_old"] = links.groupby(["new_row", "i"])["i"].transform("size")
    links["stack_new"] = links.groupby(["old_row", "j"])["j"].transform("size")
    links = links.drop(columns=["i", "j", "twin"]).rename(columns={"main": "main_link"}).sort_values(["old_row", "new_row"]).reset_index(drop=True)
    return Result(old, new, links, tol)


def report(result, units):
    """The result in words: (lines to show, warnings to show)."""
    old, new, t = result.old["lineage"].value_counts(), result.new["lineage"].value_counts(), result.tolerance
    lines, warnings = [f"{'':<12}{'older':>10}{'newer':>10}"], []
    lines += [f"{k:<12}{old.get(k, 0):>10,}{new.get(k, 0):>10,}" for k in LABELS if k in old or k in new]
    if t.source == "user":
        lines.append(f"Map error set by you: {t.value:.3g} ({units}).")
    elif t.source == "too few pairs":
        warnings.append("Too few shapes matched one to one to measure map error, so every difference above the smallest change counts as real.")
    elif t.value == 0:
        lines.append("Most matched shapes are identical, so every difference above the smallest change counts as real.")
    else:
        lines.append(f"Measured map error: differences thicker than {t.value:.3g} count as real ({units}).")
    if any(t.shift):
        warnings.append(f"The newer layer is shifted by {t.shift[0]:.3g}, {t.shift[1]:.3g} (x, y; {units}). The shift was removed for matching only; output shapes are not moved.")
    n = old.get("unsure", 0)
    if n:
        warnings.append("1 shape is 'unsure': map error could hide a change in it." if n == 1 else f"{n:,} shapes are 'unsure': map error could hide a change in them.")
    return lines, warnings
