"""ArcGIS Pro toolbox for geolineage.

Runs in ArcGIS Pro's own Python. The one extra library (shapely) lives in the "lib" folder beside
this file; run setup.bat once to put it there. Nothing in the ArcGIS Pro installation is changed.
"""
import os
import re
import sys

import arcpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS = (("lineage", "TEXT", "What happened"), ("lineage_group", "LONG", "Lineage group"),
          ("hidden_pct", "DOUBLE", "Largest change map error could hide (%)"))
CURVE_DEVIATION_M = 0.01      # curves are traced to within a centimeter


def load_engine():
    for folder in (os.path.join(HERE, "lib"), os.path.join(HERE, os.pardir, "src")):
        folder = os.path.abspath(folder)
        if os.path.isdir(folder) and folder not in sys.path:
            sys.path.insert(0, folder)
    try:
        from geolineage import engine
        return engine
    except ImportError as e:
        if "too long" in str(e):
            raise ImportError(f"Windows cannot load the library because this folder's path is too long. Move the toolbox to a shorter path. ({HERE})") from e
        if getattr(e, "name", None) == "shapely":
            raise ImportError(f"One library is missing. Run setup.bat in {HERE}, then restart ArcGIS Pro.") from e
        if getattr(e, "name", None) == "geolineage":
            raise ImportError(f"The geolineage code is missing. Keep the arcgis folder next to the src folder. ({HERE})") from e
        raise ImportError(f"The library in {os.path.join(HERE, 'lib')} does not fit this version of ArcGIS Pro. Run setup.bat again, then restart ArcGIS Pro. ({e})") from e


def in_geodatabase(path):
    folder = os.path.dirname(path).lower()
    return folder == "memory" or any(x in folder for x in (".gdb", ".sde"))


def clashes(inputs, outputs):
    """Positions of outputs that would overwrite an input layer or another output."""
    clean = lambda p: os.path.normcase(os.path.normpath(p))
    taken = {clean(arcpy.Describe(x).catalogPath) for x in inputs if x}
    bad = []
    for k, p in enumerate(outputs):
        if p and clean(p) in taken:
            bad.append(k)
        elif p:
            taken.add(clean(p))
    return bad


def default_outputs(old, new):
    """Output names that say which layer is which. None if there is no geodatabase to put them in."""
    place = arcpy.env.workspace or arcpy.env.scratchGDB
    if not place or not in_geodatabase(os.path.join(place, "x")):
        return None
    a, b = (re.sub(r"\.shp$", "", os.path.basename(x), flags=re.I).split(".")[-1] for x in (old, new))      # main.parcels -> parcels
    names = (f"{a}_older_labeled", f"{b}_newer_labeled", f"{a}_old_to_new")
    return [os.path.join(place, arcpy.ValidateTableName(n, place)) for n in names]


def working_sr(old, new):
    """Old layer's projection, else the new layer's, else an equal-area one centered on the data."""
    a, b = arcpy.Describe(old), arcpy.Describe(new)
    for name, d in (("older", a), ("newer", b)):
        if d.spatialReference.name in ("", "Unknown"):
            raise ValueError(f"The {name} layer has no coordinate system. Use Define Projection first.")
    for d in (a, b):
        if d.spatialReference.type == "Projected":
            return d.spatialReference
    e, gcs = a.extent, a.spatialReference.exportToString().split(";")[0]
    return arcpy.SpatialReference(text=(
        f'PROJCS["Lineage_equal_area",{gcs},PROJECTION["Lambert_Azimuthal_Equal_Area"],PARAMETER["False_Easting",0.0],'
        f'PARAMETER["False_Northing",0.0],PARAMETER["Central_Meridian",{(e.XMin + e.XMax) / 2:.4f}],'
        f'PARAMETER["Latitude_Of_Origin",{(e.YMin + e.YMax) / 2:.4f}],UNIT["Meter",1.0]]'))


def datum_transformation(source, target, extent):
    """Name of the recommended datum transformation, or None if both use the same datum."""
    a, b = (s.GCS if s.type == "Projected" else s for s in (source, target))
    if a.name == b.name:
        return None
    found = arcpy.ListTransformations(source, target, extent)
    return found[0] if found else None


def read_shapes(fc, sr, id_field, transformation):
    """Object IDs, shapes and IDs. Records with no shape are left out."""
    import shapely
    deviation = CURVE_DEVIATION_M / sr.metersPerUnit
    oids, wkb, ids, curves = [], [], [], 0
    # The cursor ignores the geographicTransformations environment; it has its own argument for this.
    more = {"datum_transformation": transformation} if transformation else {}
    with arcpy.da.SearchCursor(fc, ["OID@", "SHAPE@"] + ([id_field] if id_field else []), spatial_reference=sr, **more) as rows:
        for row in rows:
            shape = row[1]
            if shape is None or shape.pointCount == 0:
                continue
            if shape.hasCurves:           # WKB would silently replace each curve with a straight line
                shape, curves = shape.densify("DISTANCE", 1e9, deviation), curves + 1
            oids.append(row[0])
            wkb.append(bytes(shape.WKB))
            ids.append(row[2] if id_field else None)
    return np.array(oids, dtype=np.int64), shapely.from_wkb(np.array(wkb, dtype=object)), (ids if id_field else None), curves


def write_labels(fc, oids, table):
    taken = {f.name.lower() for f in arcpy.ListFields(fc)}
    clash = [n for n, _, _ in FIELDS if n.lower() in taken]
    if clash:
        arcpy.AddWarning(f"Replaced existing fields in the output: {', '.join(clash)}")
        arcpy.management.DeleteField(fc, clash)       # in the output copy only
    arcpy.management.AddFields(fc, [[n, t, a, 12] if t == "TEXT" else [n, t, a] for n, t, a in FIELDS])
    values = {o: (label, int(group), None if np.isnan(hidden) else float(hidden)) for o, label, group, hidden in
              zip(oids.tolist(), table["lineage"], table["lineage_group"], table["hidden_pct"])}
    with arcpy.da.UpdateCursor(fc, ["OID@"] + [f[0] for f in FIELDS]) as rows:
        for row in rows:
            rows.updateRow([row[0], *values.get(row[0], ("no shape", None, None))])


def write_links(path, links, old_oids, new_oids, old_ids, new_ids):
    text = lambda ids, rows: np.array([("" if ids[k] is None else str(ids[k])) for k in rows], dtype=str) if ids is not None else None
    cols = [("old_oid", old_oids[links.old_row]), ("new_oid", new_oids[links.new_row])]
    for name, ids, rows in (("old_id", old_ids, links.old_row), ("new_id", new_ids, links.new_row)):
        if ids is not None:
            t = text(ids, rows)
            cols.append((name, t.astype(f"U{max(1, t.dtype.itemsize // 4)}")))
    cols += [("share_old", links.share_old.values), ("share_new", links.share_new.values),
             ("main_link", links.main_link.values.astype(np.int16)), ("stack_old", links.stack_old.values.astype(np.int32)), ("stack_new", links.stack_new.values.astype(np.int32))]
    out = np.empty(len(links), dtype=[(n, v.dtype if v.dtype != np.int64 else np.int32) for n, v in cols])
    for n, v in cols:
        out[n] = v
    if arcpy.Exists(path):
        arcpy.management.Delete(path)
    arcpy.da.NumPyArrayToTable(out, path)


def parameter(name, label, kind, direction="Input", required=True, **more):
    p = arcpy.Parameter(name=name, displayName=label, datatype=kind, direction=direction, parameterType="Required" if required else "Optional")
    for k, v in more.items():
        setattr(p, k, v)
    return p


class Toolbox:
    def __init__(self):
        self.label = "Geolineage"
        self.alias = "geolineage"
        self.tools = [ComparePolygonVersions]


class ComparePolygonVersions:
    def __init__(self):
        self.label = "Compare Polygon Versions"
        self.description = ("Compares two versions of a polygon layer and labels each shape as unchanged, renumbered, reshaped, split, "
                            "merged, redrawn, new, retired or unsure. Shapes are matched by position, not by ID.")

    def getParameterInfo(self):
        ps = [
            parameter("old_features", "Older polygons", "GPFeatureLayer"),
            parameter("new_features", "Newer polygons", "GPFeatureLayer"),
            parameter("old_id", "ID field in older polygons", "Field", required=False, parameterDependencies=["old_features"]),
            parameter("new_id", "ID field in newer polygons", "Field", required=False, parameterDependencies=["new_features"]),
            parameter("out_old", "Output: older polygons, labeled", "DEFeatureClass", "Output"),
            parameter("out_new", "Output: newer polygons, labeled", "DEFeatureClass", "Output"),
            parameter("out_links", "Output: old-to-new table", "DETable", "Output"),
            parameter("tolerance", "Thickness that counts as a real change, in map units (blank = measure it)", "GPDouble", required=False, category="Settings"),
            parameter("min_change", "Smallest change that counts (%)", "GPDouble", required=False, category="Settings", value=1.0),
        ]
        for p in ps[:2]:
            p.filter.list = ["Polygon"]
        for p in ps[2:4]:
            p.filter.list = ["Text", "Short", "Long", "BigInteger", "Double", "GUID"]
        style = os.path.join(HERE, "lineage.lyrx")
        if os.path.exists(style):
            ps[4].symbology = ps[5].symbology = style
        return ps

    def updateParameters(self, ps):
        # Offer the same ID field for the newer layer when it has one.
        if ps[2].altered and ps[2].valueAsText and ps[1].valueAsText and not ps[3].altered:
            try:
                if ps[2].valueAsText.lower() in {f.name.lower() for f in arcpy.ListFields(ps[1].valueAsText)}:
                    ps[3].value = ps[2].valueAsText
            except (OSError, RuntimeError):
                pass
        if ps[0].valueAsText and ps[1].valueAsText:
            for p, name in zip(ps[4:7], default_outputs(ps[0].valueAsText, ps[1].valueAsText) or ()):
                if not p.altered:
                    p.value = name

    def updateMessages(self, ps):
        for p in ps[4:7]:
            if p.valueAsText and not in_geodatabase(p.valueAsText):
                p.setErrorMessage("Save this in a geodatabase.")
        try:
            for k in clashes([p.valueAsText for p in ps[:2]], [p.valueAsText for p in ps[4:7]]):
                ps[4 + k].setErrorMessage("This would overwrite an input layer or another output. Choose another name.")
        except (OSError, RuntimeError):
            pass                                  # an input is not readable yet; ArcGIS Pro reports that itself
        if bool(ps[2].valueAsText) != bool(ps[3].valueAsText):
            ps[3 if ps[2].valueAsText else 2].setWarningMessage("Set both ID fields, or renumbered shapes will be reported as unchanged.")
        if ps[7].value is not None and ps[7].value < 0:
            ps[7].setErrorMessage("Enter zero or more.")
        if ps[8].value is not None and not 0 <= ps[8].value < 100:
            ps[8].setErrorMessage("Enter a percentage from 0 to 100.")

    def execute(self, ps, messages):
        old, new, id_old, id_new, out_old, out_new, out_links = (p.valueAsText for p in ps[:7])
        say, warn = arcpy.AddMessage, arcpy.AddWarning
        try:
            engine = load_engine()
            for layer, name in ((old, "older"), (new, "newer")):
                if not int(arcpy.management.GetCount(layer)[0]):
                    raise ValueError(f"The {name} layer has no shapes to compare.")
            sr = working_sr(old, new)
            if clashes([old, new], [out_old, out_new, out_links]):
                raise ValueError("An output would overwrite an input layer or another output. Choose another name.")
        except (ImportError, ValueError) as e:
            arcpy.AddError(str(e))
            raise arcpy.ExecuteError from None
        both = bool(id_old and id_new)
        arcpy.SetProgressor("default", "Copying the layers...")
        shapes = []
        for src, dst, field, name in ((old, out_old, id_old, "older"), (new, out_new, id_new, "newer")):
            arcpy.management.CopyFeatures(src, dst)          # honors selections; the inputs are never edited
            if field and field.lower() not in {f.name.lower() for f in arcpy.ListFields(dst)}:
                arcpy.AddError(f"The field {field} was not carried into the output. If the {name} layer has a join, remove the join or export the layer first.")
                raise arcpy.ExecuteError
            here = arcpy.Describe(dst).spatialReference
            change = datum_transformation(here, sr, arcpy.Describe(dst).extent)
            if change:
                say(f"Datum transformation for the {name} layer: {change}")
            elif here.GCS.name != sr.GCS.name if here.type == "Projected" else here.name != sr.GCS.name:
                warn(f"No datum transformation was found for the {name} layer; it may look shifted.")
            arcpy.SetProgressorLabel(f"Reading the {name} polygons...")
            got = read_shapes(dst, sr, field, change)
            total = int(arcpy.management.GetCount(dst)[0])
            if total > len(got[0]):
                warn(f"{total - len(got[0]):,} {name} records have no shape and were skipped.")
            if got[3]:
                say(f"{got[3]:,} {name} shapes contain true curves; they were traced to within 1 cm.")
            if not len(got[0]):
                arcpy.AddError(f"The {name} layer has no shapes to compare.")
                raise arcpy.ExecuteError
            shapes.append(got)
        (oo, og, oi, _), (no, ng, ni, _) = shapes
        arcpy.SetProgressorLabel("Matching shapes...")
        error, least = ps[7].value, ps[8].value
        r = engine.run(og, ng, oi if both else None, ni if both else None, tolerance="auto" if error is None else float(error),
                       min_change=0.01 if least is None else least / 100)
        arcpy.SetProgressorLabel("Writing results...")
        write_labels(out_old, oo, r.old)
        write_labels(out_new, no, r.new)
        write_links(out_links, r.links, oo, no, oi, ni)

        lines, warnings = engine.report(r, sr.linearUnitName.lower().replace("_", " "))
        for line in lines:
            say(line)
        for line in warnings:
            warn(line)
