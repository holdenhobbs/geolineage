# geolineage

Find which polygons were split, merged, reshaped or renumbered between two versions of a map layer.

![San Francisco parcels in 2010 and 2020, colored by what happened to them](docs/example.png)

It matches the shapes themselves, so it works even when parcel or tract IDs change. Use it from Python, the command line or ArcGIS Pro.

## Installation

```
pip install https://github.com/holdenhobbs/geolineage/archive/refs/heads/main.zip
```

## Usage

```python
import geopandas as gpd
from geolineage import compare

old = gpd.read_file("parcels_2015.shp")
new = gpd.read_file("parcels_2025.shp")
result = compare(old, new, "PARCEL_ID", "PARCEL_ID")      # the ID column in each, if there is one

print(result)    # how many were split, merged, ...
result.old       # the old layer, labeled
result.new       # the new layer, labeled
result.links     # which old shape became which new shape
```

Or from the command line:

```
geolineage parcels_2015.shp parcels_2025.shp --id-old PARCEL_ID -o changes.gpkg
```

To practice, use the Denver census tracts in `samples`. Their ID column is `GEOID`.

### ArcGIS Pro

1. Download this repository and unzip it to a short path, such as `Documents\geolineage`.
2. Run `arcgis\setup.bat` once.
3. In ArcGIS Pro, add the toolbox `arcgis\Geolineage.pyt` and run **Compare Polygon Versions**.

## Labels

| Label | Meaning |
|---|---|
| unchanged | same shape, same ID |
| renumbered | same shape, new ID |
| reshaped | still one shape, but its boundary moved |
| split | one shape became several |
| merged | several shapes became one |
| redrawn | several shapes became several others |
| new, retired | nothing matches it in the other version |
| unsure | looks unchanged, but the maps are too rough to be certain |

## Accuracy

In San Francisco's parcel records from 2010 to 2020, it exactly matched 134 of 138 splits and 138 of 139 merges. On census tracts in three states it wasn't tuned on, it labeled 97 to 99% of unchanged tracts correctly, and found 76 to 90% of boundary moves of 1% or more.

See [the details](docs/details.md) for the full tests, how it tells real changes from sloppy redrawing, and what the output columns mean.

## Limitations

- Small boundary moves can be missed.
- It hasn't been tested on parcels that were completely redrawn between versions.
- The ArcGIS Pro tool was tested in version 3.7 with an Advanced license.

## License

MIT. Sample data: U.S. Census Bureau. Picture: City and County of San Francisco parcel data (public domain).
