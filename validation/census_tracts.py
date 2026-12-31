"""Check geolineage against the Census Bureau's own 2010-to-2020 tract comparison.

    python validation/census_tracts.py 08 13 39        (state codes: Colorado, Georgia, Ohio)

Downloads about 15-60 MB per state into validation/data the first time.
"""
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd
import pandas as pd

from geolineage import compare

DATA = Path(__file__).parent / "data"
SITE = "https://www2.census.gov/geo/"


def download(path):
    file = DATA / path.rsplit("/", 1)[1]
    if not file.exists():
        DATA.mkdir(exist_ok=True)
        part = file.with_suffix(".part")
        urllib.request.urlretrieve(SITE + path, part)
        part.rename(file)
    return file


def check(state):
    old = gpd.read_file(download(f"tiger/TIGER2010/TRACT/2010/tl_2010_{state}_tract10.zip")).to_crs(5070)
    new = gpd.read_file(download(f"tiger/TIGER2020/TRACT/tl_2020_{state}_tract.zip")).to_crs(5070)
    census = pd.read_csv(download(f"docs/maps-data/data/rel2020/tract/tab20_tract20_tract10_st{state}.txt"),
                         sep="|", encoding="utf-8-sig", dtype={"GEOID_TRACT_10": str, "GEOID_TRACT_20": str})

    # The Census Bureau measured these overlaps on one corrected base map, so redrawn lines don't count as change.
    total = lambda end: census[f"AREALAND_{end}"] + census[f"AREAWATER_{end}"]
    shared, a, b = total("PART"), total("TRACT_10"), total("TRACT_20")
    census["change"] = 1 - shared / (a + b - shared)
    truth = old["GEOID10"].map(census.groupby("GEOID_TRACT_10")["change"].min())

    result = compare(old, new, "GEOID10", "GEOID")
    label = result.old["lineage"].replace("renumbered", "unchanged")
    matched = label.isin(["unchanged", "reshaped", "unsure"])
    same, changed, big = (label[matched & x] for x in (truth == 0, truth >= 0.01, truth >= 0.10))

    main = census[(shared / a >= 0.5) | (shared / b >= 0.5)]
    theirs = set(zip(main["GEOID_TRACT_10"], main["GEOID_TRACT_20"]))
    links = result.links[result.links["main_link"]]
    ours = set(zip(links["old_id"], links["new_id"]))
    return {"state": state, "unchanged tracts": len(same), "called unchanged %": 100 * (same == "unchanged").mean(),
            "called reshaped %": 100 * (same == "reshaped").mean(), "tracts changed 1%+": len(changed),
            "found %": 100 * (changed == "reshaped").mean(), "changed 10%+": len(big), "of those, missed": (big == "unchanged").sum(),
            "Census main links": len(theirs), "also ours": len(theirs & ours), "only ours": len(ours - theirs)}


if __name__ == "__main__":
    print(pd.DataFrame([check(s) for s in sys.argv[1:] or ["08", "13", "39", "48"]]).round(1).T.to_string(header=False))
