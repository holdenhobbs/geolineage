"""ArcGIS Pro toolbox tests. Skipped unless run with ArcGIS Pro's Python, after arcgis/setup.bat."""
import importlib.machinery
import importlib.util
import os
import uuid

import pytest

arcpy = pytest.importorskip("arcpy")

TOOLBOX = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "arcgis", "Geolineage.pyt")
arcpy.SetLogHistory(False)
arcpy.SetLogMetadata(False)
arcpy.ImportToolbox(TOOLBOX)
UTM = arcpy.SpatialReference(32614)
OLD = {"same": (0, 0, 10, 10), "renamed": (20, 0, 30, 10), "parent": (40, 0, 50, 10), "m1": (60, 0, 70, 10), "m2": (70, 0, 80, 10), "grows": (90, 0, 100, 10), "gone": (120, 0, 130, 10)}
NEW = {"same": (0, 0, 10, 10), "renamed2": (20, 0, 30, 10), "c1": (40, 0, 44, 10), "c2": (44, 0, 50, 10), "m": (60, 0, 80, 10), "grows": (90, 0, 104, 10), "fresh": (140, 0, 150, 10)}
WANT = {"same": "unchanged", "renamed": "renumbered", "parent": "split", "m1": "merged", "m2": "merged", "grows": "reshaped", "gone": "retired"}
CURVE = {"curveRings": [[[0, 0], [0, 10], {"c": [[10, 10], [5, 15]]}, [10, 0], [0, 0]]], "spatialReference": {"wkid": 32614}}


def rect(x0, y0, x1, y1):
    x0, y0, x1, y1 = (v + o for v, o in zip((x0, y0, x1, y1), (500000, 3700000) * 2))
    return arcpy.Polygon(arcpy.Array([arcpy.Point(*p) for p in ((x0, y0), (x0, y1), (x1, y1), (x1, y0))]), UTM)


@pytest.fixture(scope="session")
def gdb(tmp_path_factory):
    d = tmp_path_factory.mktemp("t")
    return arcpy.management.CreateFileGDB(str(d), "t.gdb")[0]


def make(gdb, shapes, sr=UTM, kind="TEXT", ids=None):
    fc = arcpy.management.CreateFeatureclass(gdb, "f" + uuid.uuid4().hex[:8], "POLYGON", spatial_reference=UTM)[0]
    arcpy.management.AddField(fc, "pid", kind)
    with arcpy.da.InsertCursor(fc, ["SHAPE@", "pid"]) as rows:
        for k, (name, s) in enumerate(shapes.items()):
            rows.insertRow([rect(*s) if isinstance(s, tuple) else s, ids[k] if ids else name])
    if sr is not UTM:
        out = os.path.join(gdb, "p" + uuid.uuid4().hex[:8])
        change = arcpy.ListTransformations(UTM, sr, arcpy.Describe(fc).extent)      # as the tool does
        fc = arcpy.management.Project(fc, out, sr, change[0] if change else None)[0]
    return fc


def run(gdb, old, new, **more):
    outs = [os.path.join(gdb, x + uuid.uuid4().hex[:8]) for x in ("a", "b", "c")]
    r = arcpy.geolineage.ComparePolygonVersions(old, new, "pid", "pid", *outs, **more)
    return *outs, r


def labels(fc):
    return dict(arcpy.da.SearchCursor(fc, ["pid", "lineage"]))


def test_labels_links_and_inputs_untouched(gdb):
    old, new = make(gdb, OLD), make(gdb, NEW)
    a, b, c, r = run(gdb, old, new)
    assert labels(a) == WANT
    assert labels(b)["c1"] == "split" and labels(b)["fresh"] == "new"
    share = {(o, n): s for o, n, s in arcpy.da.SearchCursor(c, ["old_id", "new_id", "share_old"])}
    assert share["parent", "c1"] == pytest.approx(0.4, abs=1e-3)
    oid = dict(arcpy.da.SearchCursor(a, ["pid", "OID@"]))
    assert {o for o, p in arcpy.da.SearchCursor(c, ["old_oid", "old_id"]) if p == "parent"} == {oid["parent"]}
    assert "lineage" not in [f.name for f in arcpy.ListFields(old)]


def test_true_curves_are_not_flattened(gdb):
    straight = arcpy.Polygon(arcpy.Array([arcpy.Point(*p) for p in ((0, 0), (0, 10), (10, 10), (10, 0))]), UTM)
    a, _, _, r = run(gdb, make(gdb, {"x": arcpy.AsShape(CURVE, True)}), make(gdb, {"x": straight}))
    assert labels(a) == {"x": "reshaped"}                    # flattened, both would be the same square
    assert "true curves" in r.getMessages()
    a, _, _, _ = run(gdb, make(gdb, {"x": arcpy.AsShape(CURVE, True)}), make(gdb, {"x": arcpy.AsShape(CURVE, True)}))
    assert labels(a) == {"x": "unchanged"}


def test_records_without_a_shape_are_skipped(gdb):
    a, _, _, r = run(gdb, make(gdb, {**OLD, "empty": None}), make(gdb, NEW))
    assert labels(a) == {**WANT, "empty": "no shape"} and "1 older records have no shape" in r.getMessages()


def test_selection_is_honored(gdb):
    arcpy.management.MakeFeatureLayer(make(gdb, OLD), "picked", "pid IN ('same', 'parent')")
    a, _, _, _ = run(gdb, "picked", make(gdb, NEW))
    assert labels(a) == {"same": "unchanged", "parent": "split"}


@pytest.mark.parametrize("wkid", [4326, 4269, 2277, 4267])      # degrees, degrees, US feet, another datum
def test_other_coordinate_systems(gdb, wkid):
    sr = arcpy.SpatialReference(wkid)
    big = lambda d: {k: tuple(v * 100 for v in s) for k, s in d.items()}
    a, _, _, _ = run(gdb, make(gdb, big(OLD), sr), make(gdb, big(NEW), sr))
    assert labels(a) == WANT


@pytest.mark.parametrize("wkid", [4326, 4267])
def test_layers_in_different_coordinate_systems(gdb, wkid):
    big = lambda d: {k: tuple(v * 100 for v in s) for k, s in d.items()}
    a, _, _, _ = run(gdb, make(gdb, big(OLD)), make(gdb, big(NEW), arcpy.SpatialReference(wkid)))
    assert labels(a) == WANT


def test_number_ids_match_text_ids_and_empty_ids_do_not(gdb):
    shapes = {k: OLD[k] for k in ("same", "renamed", "parent")}
    a, _, _, _ = run(gdb, make(gdb, shapes, kind="LONG", ids=[1, 2, None]), make(gdb, shapes, ids=["1", "2", None]))
    assert [r[0] for r in arcpy.da.SearchCursor(a, ["lineage"])] == ["unchanged", "unchanged", "renumbered"]


def test_running_again_on_its_own_output(gdb):
    a, b, _, _ = run(gdb, make(gdb, OLD), make(gdb, NEW))
    again, _, _, _ = run(gdb, a, b)
    assert labels(again) == WANT


def test_user_tolerance(gdb):
    a, _, _, _ = run(gdb, make(gdb, OLD), make(gdb, NEW), tolerance=5)
    assert labels(a)["grows"] in ("unsure", "unchanged")


def test_shapefile_output_and_bad_settings_are_refused(gdb, tmp_path):
    old, new = make(gdb, OLD), make(gdb, NEW)
    with pytest.raises(arcpy.ExecuteError, match="geodatabase"):
        arcpy.geolineage.ComparePolygonVersions(old, new, "pid", "pid", str(tmp_path / "a.shp"), gdb + "/z1", gdb + "/z2")
    with pytest.raises(arcpy.ExecuteError, match="zero or more"):
        run(gdb, old, new, tolerance=-1)


def test_default_output_names_tell_the_layers_apart(gdb):
    loader = importlib.machinery.SourceFileLoader("geolineage_toolbox", TOOLBOX)
    box = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(box)
    with arcpy.EnvManager(workspace=gdb):
        names = [os.path.basename(p) for p in box.default_outputs("City parcels", r"C:\x\y.gdb\City parcels")]
        assert names == ["City_parcels_older_labeled", "City_parcels_newer_labeled", "City_parcels_old_to_new"]
        names = [os.path.basename(p) for p in box.default_outputs("main.tracts_2010", r"C:\\x\\Lots.shp")]
        assert names == ["tracts_2010_older_labeled", "Lots_newer_labeled", "tracts_2010_old_to_new"]
        tool = box.ComparePolygonVersions()
        ps = tool.getParameterInfo()
        ps[0].value, ps[1].value = make(gdb, OLD), make(gdb, NEW)
        tool.updateParameters(ps)
        assert ps[4].valueAsText.endswith("_older_labeled") and ps[5].valueAsText.endswith("_newer_labeled")


def test_outputs_can_never_replace_an_input(gdb):
    old, new = make(gdb, OLD), make(gdb, NEW)
    out = lambda: os.path.join(gdb, "o" + uuid.uuid4().hex[:8])
    same = out()
    with arcpy.EnvManager(overwriteOutput=True):
        for outputs in ((new, out(), out()), (out(), old.upper(), out()), (same, same, out())):
            with pytest.raises(arcpy.ExecuteError, match="overwrite an input"):
                arcpy.geolineage.ComparePolygonVersions(old, new, "pid", "pid", *outputs)
    assert [int(arcpy.management.GetCount(f)[0]) for f in (old, new)] == [len(OLD), len(NEW)]


def test_joined_layer_gives_a_clear_error(gdb):
    table = arcpy.management.CreateTable(gdb, "t" + uuid.uuid4().hex[:8])[0]
    arcpy.management.AddField(table, "key", "TEXT")
    arcpy.management.MakeFeatureLayer(make(gdb, OLD), "joined")
    arcpy.management.AddJoin("joined", "pid", table, "key")
    field = next(f.name for f in arcpy.ListFields("joined") if f.name.endswith(".pid"))
    outs = [os.path.join(gdb, x + uuid.uuid4().hex[:8]) for x in ("a", "b", "c")]
    with pytest.raises(arcpy.ExecuteError, match="remove the join"):
        arcpy.geolineage.ComparePolygonVersions("joined", make(gdb, NEW), field, "pid", *outs)


def test_empty_layer_gives_a_clear_error(gdb):
    with pytest.raises(arcpy.ExecuteError, match="no shapes to compare"):
        run(gdb, make(gdb, {}), make(gdb, NEW))
