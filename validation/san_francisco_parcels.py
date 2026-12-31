"""Check geolineage against San Francisco's own record of parcel splits and merges, 2010 to 2020.

    python validation/san_francisco_parcels.py

Each retired parcel and its replacements carry the same Public Works project number, so the true
splits and merges are known without looking at the shapes. Downloads about 175 MB the first time.
"""
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from geolineage import compare

DATA = Path(__file__).parent / "data"
URL = "https://data.sf.gov/resource/acdm-wktn.geojson?"
COLUMNS = "blklot,date_map_add,date_map_drop,project_id_add,project_id_drop,shape"
START, END = pd.Timestamp("2010-01-01"), pd.Timestamp("2020-01-01")
PAGE = 60_000


def load():
    DATA.mkdir(exist_ok=True)
    pages = []
    while not pages or len(pages[-1]) == PAGE:
        file = DATA / f"san_francisco_{len(pages)}.geojson"
        if not file.exists():
            query = {"$select": COLUMNS, "$order": ":id", "$limit": PAGE, "$offset": PAGE * len(pages)}
            part = file.with_suffix(".part")
            urllib.request.urlretrieve(URL + urllib.parse.urlencode(query), part)
            part.rename(file)
        pages.append(gpd.read_file(file))
    p = pd.concat(pages, ignore_index=True)
    p = p[~(p.geometry.isna() | p.geometry.is_empty)].to_crs(7131).reset_index(drop=True)
    p["geometry"] = p.make_valid()
    p["added"] = pd.to_datetime(p["date_map_add"]).fillna(pd.Timestamp("1900-01-01"))
    p["dropped"] = pd.to_datetime(p["date_map_drop"]).fillna(pd.Timestamp("2100-01-01"))
    p["shape"] = pd.factorize(p.geometry.normalize().to_wkb())[0]       # condo units share one shape
    return p


def true_families(p):
    """Number the families of shapes joined by projects that retired something between the two dates."""
    retired = p[(p["dropped"] > START) & (p["dropped"] <= END) & p["project_id_drop"].notna()]
    created = p[(p["added"] > START) & (p["added"] <= END) & p["project_id_add"].isin(retired["project_id_drop"])]
    shapes = np.r_[retired["shape"], created["shape"]]
    projects, names = pd.factorize(np.r_[retired["project_id_drop"], created["project_id_add"]])
    first = p["shape"].max() + 1
    size = first + len(names)
    family = connected_components(coo_matrix((np.ones(len(shapes)), (shapes, first + projects)), shape=(size, size)), directed=False)[1]
    return family, set(family[shapes])


def main():
    p = load()
    old, new = (p[(p["added"] <= day) & (p["dropped"] > day)].reset_index(drop=True) for day in (START, END))
    result = compare(old, new, "blklot", "blklot")
    print(result, end="\n\n")

    family, touched = true_families(p)
    members = lambda layer, key: layer.groupby(key)["shape"].agg(frozenset)
    truth = [members(d, family[d["shape"]]) for d in (old, new)]
    found = [members(d, "lineage_group") for d in (result.old, result.new)]
    ours = {(shapes, found[1].get(group)) for group, shapes in found[0].items()}
    score = {"split": [], "merged": []}
    for f in touched:
        a, b = (t.get(f, frozenset()) for t in truth)
        if len(a) == 1 and len(b) > 1:
            score["split"].append((a, b) in ours)
        elif len(a) > 1 and len(b) == 1:
            score["merged"].append((a, b) in ours)
    for name, hits in score.items():
        print(f"{name}: {sum(hits)} of {len(hits)} matched exactly")


if __name__ == "__main__":
    main()
