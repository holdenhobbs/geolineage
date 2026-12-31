"""GeoPandas front end: check the layers, pick coordinates, run the engine, attach the results."""
from __future__ import annotations

import warnings
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd

from .engine import COLUMNS, LABELS, Tolerance, report, run


@dataclass
class Lineage:
    """Result of :func:`compare`."""
    old: gpd.GeoDataFrame
    new: gpd.GeoDataFrame
    links: pd.DataFrame
    tolerance: Tolerance
    units: str

    def summary(self) -> pd.DataFrame:
        """Count of polygons per label in each version."""
        c = {k: d["lineage"].value_counts() for k, d in (("old", self.old), ("new", self.new))}
        return pd.DataFrame(c).reindex(LABELS).fillna(0).astype(int)

    def __str__(self):
        lines, warnings = report(self, self.units)
        return "\n".join(lines + [f"Note: {w}" for w in warnings])


def _prepare(gdf, name):
    if not isinstance(gdf, gpd.GeoDataFrame):
        raise TypeError(f"{name} layer must be a GeoDataFrame")
    if gdf.crs is None:
        raise ValueError(f"{name} layer has no coordinate system; set one with .set_crs() first")
    if not len(gdf):
        raise ValueError(f"{name} layer is empty")
    g = gdf.geometry
    empty = (g.isna() | g.is_empty).values
    if empty.any():
        raise ValueError(f"{name} layer has {empty.sum()} features with no geometry; drop or repair them first")
    if not g.geom_type.isin(["Polygon", "MultiPolygon"]).all():
        raise ValueError(f"{name} layer must contain only polygons")


def _working_crs(old, new):
    """The old layer's CRS if projected, otherwise an equal-area CRS centered on the data, in meters."""
    if old.crs.is_projected:
        return old.crs
    if new.crs.is_projected:
        return new.crs
    w, s, e, n = old.to_crs(4326).total_bounds
    return f"+proj=laea +lat_0={(s + n) / 2:.4f} +lon_0={(w + e) / 2:.4f} +datum=WGS84 +units=m"


def _attach(gdf, result):
    """A copy of the layer with the result columns added."""
    taken = [c for c in gdf.columns if str(c).lower() in COLUMNS]
    if taken:
        warnings.warn(f"replacing existing columns in the output: {', '.join(taken)}", stacklevel=3)
    out = gdf.drop(columns=taken)
    for col in COLUMNS:
        out[col] = result[col].values
    return out


def compare(old, new, id_old=None, id_new=None, *, tolerance="auto", min_change=0.01) -> Lineage:
    """Compare two versions of a polygon layer.

    Parameters
    ----------
    old, new : GeoDataFrame
    id_old, id_new : str, optional
        ID columns; give both or neither. Without them, renumbered shapes are reported as unchanged.
    tolerance : "auto" or float
        How thick a mismatch must be to count as a real change, in the units of the old layer's
        projection (meters if it is in degrees). "auto" measures it from the two layers.
    min_change : float
        Differences smaller than this share of the shape never count as a change (0.01 = 1%).
    """
    _prepare(old, "old"), _prepare(new, "new")
    for gdf, col, name in ((old, id_old, "old"), (new, id_new, "new")):
        if col is not None and col not in gdf.columns:
            raise KeyError(f"{name} layer has no column {col!r}")
    if (id_old is None) != (id_new is None):
        raise ValueError("give an ID column for both layers, or for neither")
    crs = _working_crs(old, new)
    r = run(*(np.asarray(d.geometry.to_crs(crs).values) for d in (old, new)),
            None if id_old is None else old[id_old].values, None if id_new is None else new[id_new].values,
            tolerance=tolerance, min_change=min_change)
    a, b = _attach(old, r.old), _attach(new, r.new)
    links = r.links
    if id_old is not None:
        links.insert(0, "new_id", new[id_new].values[links.new_row])
        links.insert(0, "old_id", old[id_old].values[links.old_row])
    unit = gpd.GeoSeries([], crs=crs).crs.axis_info[0].unit_name.replace("metre", "meter")
    return Lineage(a, b, links, r.tolerance, unit)
