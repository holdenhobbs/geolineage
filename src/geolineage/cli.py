"""Command line: geolineage OLD NEW -o result.gpkg"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import pyogrio

from . import __version__
from .core import compare


def _tolerance(text):
    if text == "auto":
        return text
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be 'auto' or a number") from None
    if not value >= 0:
        raise argparse.ArgumentTypeError("must be zero or more")
    return value


def build_parser():
    p = argparse.ArgumentParser(prog="geolineage", description="Work out what happened to each polygon between two versions of a layer.")
    p.add_argument("old", help="older layer: any vector file GDAL reads (.gpkg, .shp, .geojson, .gdb ...)")
    p.add_argument("new", help="newer layer")
    p.add_argument("-o", "--output", required=True, help="GeoPackage to write (layers: old, new, links)")
    p.add_argument("--id-old", help="ID column in the old layer")
    p.add_argument("--id-new", help="ID column in the new layer (default: same as --id-old)")
    p.add_argument("--layer-old", help="layer name, if the old file holds several")
    p.add_argument("--layer-new", help="layer name, if the new file holds several")
    p.add_argument("--tolerance", type=_tolerance, default="auto", help="how thick a mismatch must be to count as real, in map units (default: measured from the layers)")
    p.add_argument("--min-change", type=float, default=0.01, help="smallest share of a shape that counts as a change (default 0.01)")
    p.add_argument("--links-csv", help="also write the old-to-new table as CSV")
    p.add_argument("--overwrite", action="store_true", help="replace existing output files")
    p.add_argument("--version", action="version", version=__version__)
    return p


def check_outputs(args):
    """Refuse, before any work is done, anything that could lose the user's data."""
    out, table = Path(args.output), Path(args.links_csv) if args.links_csv else None
    if out.suffix.lower() != ".gpkg":
        raise ValueError("--output must end in .gpkg")
    if table and table.resolve() == out.resolve():
        raise ValueError("--output and --links-csv must be different files")
    inputs = {Path(x).resolve() for x in (args.old, args.new)}
    for f in filter(None, (out, table)):
        if f.resolve() in inputs:
            raise ValueError(f"{f} is also an input; choose another output name")
        if not f.absolute().parent.is_dir():
            raise ValueError(f"the folder {f.absolute().parent} does not exist")
        if f.exists() and not args.overwrite:
            raise ValueError(f"{f} already exists; use --overwrite to replace it")
    if out.exists():
        other = set(gpd.list_layers(out)["name"]) - {"old", "new", "links"}
        if other:
            raise ValueError(f"{out} holds other layers ({', '.join(sorted(other))}); choose another output name")
    return out, table


def write(result, out, table):
    """Write to a temporary file first, so a failure never damages an earlier result."""
    part = out.with_name(out.stem + ".partial.gpkg")
    try:
        part.unlink(missing_ok=True)
        result.old.to_file(part, layer="old", driver="GPKG")
        result.new.to_file(part, layer="new", driver="GPKG")
        pyogrio.write_dataframe(result.links, part, layer="links", driver="GPKG")
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    if table:
        result.links.to_csv(table, index=False)


def main(argv=None):
    args = build_parser().parse_args(argv)
    read = lambda f, layer: gpd.read_file(f, **({"layer": layer} if layer else {}))
    try:
        out, table = check_outputs(args)
        result = compare(read(args.old, args.layer_old), read(args.new, args.layer_new), args.id_old, args.id_new or args.id_old,
                         tolerance=args.tolerance, min_change=args.min_change)
        write(result, out, table)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as e:
        print(f"geolineage: {e.args[0] if isinstance(e, KeyError) else e}", file=sys.stderr)
        return 2
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
