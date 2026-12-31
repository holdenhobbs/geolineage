import geopandas as gpd
import numpy as np
import pytest
import shapely
import shapely.affinity
from geopandas.testing import assert_geodataframe_equal
from shapely.geometry import Point, box

from geolineage import compare
from geolineage.cli import main

CRS = 32614


def layer(shapes, crs=CRS):
    return gpd.GeoDataFrame({"id": list(shapes)}, geometry=list(shapes.values()), crs=crs)


def labels(gdf):
    return dict(zip(gdf["id"], gdf["lineage"]))


def grid(n=12, size=100.0):
    return {f"p{r}_{c}": box(c * size, r * size, (c + 1) * size, (r + 1) * size) for r in range(n) for c in range(n)}


def redraw(shapes, error, seed=0, shift=(0, 0)):
    """Move every corner a little; neighbours share corners, so they move together."""
    rng, moved = np.random.default_rng(seed), {}

    def f(xy):
        return np.array([np.add(moved.setdefault(tuple(np.round(p, 6)), p + rng.normal(0, error, 2)), shift) for p in xy])

    return {k: shapely.transform(shapely.segmentize(g, 25), f) for k, g in shapes.items()}


BASIC_OLD = {"same": box(0, 0, 10, 10), "renamed": box(20, 0, 30, 10), "parent": box(40, 0, 50, 10), "m1": box(60, 0, 70, 10),
             "m2": box(70, 0, 80, 10), "grows": box(90, 0, 100, 10), "gone": box(120, 0, 130, 10)}
BASIC_NEW = {"same": box(0, 0, 10, 10), "renamed2": box(20, 0, 30, 10), "c1": box(40, 0, 44, 10), "c2": box(44, 0, 50, 10),
             "m": box(60, 0, 80, 10), "grows": box(90, 0, 104, 10), "fresh": box(140, 0, 150, 10)}


def test_every_basic_label():
    r = compare(layer(BASIC_OLD), layer(BASIC_NEW), "id", "id")
    assert labels(r.old) == {"same": "unchanged", "renamed": "renumbered", "parent": "split", "m1": "merged", "m2": "merged", "grows": "reshaped", "gone": "retired"}
    assert labels(r.new) == {"same": "unchanged", "renamed2": "renumbered", "c1": "split", "c2": "split", "m": "merged", "grows": "reshaped", "fresh": "new"}


def test_links_carry_area_shares():
    k = compare(layer(BASIC_OLD), layer(BASIC_NEW), "id", "id").links.set_index(["old_id", "new_id"])
    assert k.loc[("parent", "c1"), "share_old"] == pytest.approx(0.4)
    assert k.loc[("parent", "c2"), "share_old"] == pytest.approx(0.6)
    assert k.loc[("m1", "m"), "share_new"] == pytest.approx(0.5)


def test_redrawn_when_many_become_many():
    r = compare(layer({"a": box(0, 0, 10, 10), "b": box(10, 0, 20, 10)}), layer({"x": box(0, 0, 16, 10), "y": box(16, 0, 20, 10)}), "id", "id")
    assert labels(r.old) == {"a": "redrawn", "b": "redrawn"} and labels(r.new) == {"x": "redrawn", "y": "redrawn"}


def test_without_ids_nothing_is_renumbered():
    r = compare(layer(BASIC_OLD), layer(BASIC_NEW))
    assert "renumbered" not in set(r.old["lineage"])
    assert "old_id" not in r.links


def test_vertex_order_and_extra_vertices_do_not_matter():
    sq = box(0, 0, 10, 10)
    r = compare(layer({"a": sq}), layer({"a": shapely.reverse(shapely.segmentize(sq, 1))}), "id", "id")
    assert labels(r.old) == {"a": "unchanged"}


def test_stacked_condo_units():
    lot = box(0, 0, 10, 10)
    r = compare(layer({"u1": lot, "u2": lot, "n": box(10, 0, 20, 10)}), layer({"u1": lot, "u9": lot, "n": box(10, 0, 20, 10)}), "id", "id")
    assert labels(r.old) == {"u1": "unchanged", "u2": "renumbered", "n": "unchanged"}
    assert labels(r.new)["u9"] == "renumbered"


def test_condo_links_do_not_multiply():
    lot = box(0, 0, 10, 10)
    old = layer({f"u{k}": lot for k in range(200)})
    links = compare(old, layer({f"u{k}": lot for k in range(1, 202)}), "id", "id").links
    kept = links[links.old_id == links.new_id]
    assert len(kept) == 199 and len(links) == 199 + 2          # u0 -> u200, u201
    assert set(kept.stack_old) == {1} and set(links[links.old_id == "u0"].stack_new) == {2}


@pytest.mark.parametrize("ids", [("id", "id"), (None, None)])
def test_values_carried_across_condo_stacks_add_up(ids):
    lot, half = box(0, 0, 10, 10), box(20, 0, 25, 10)
    old = layer({"u1": lot, "u2": lot, "u3": lot, "p": box(20, 0, 30, 10)})
    new = layer({"u1": lot, "u2": lot, "x1": half, "x2": half, "y": box(25, 0, 30, 10)})
    k = compare(old, new, *ids).links
    carried = 100 * k.share_old / k.stack_new
    assert carried.sum() == pytest.approx(400)
    assert carried[k.new_row.isin([2, 3])].tolist() == pytest.approx([25, 25])


@pytest.mark.parametrize("other", [shapely.segmentize(box(0, 0, 10, 10), 3), box(0, 0, 10 + 1e-9, 10)])
def test_nearly_identical_stacked_shapes_match_themselves(other):
    old = layer({"u1": box(0, 0, 10, 10), "u2": other})
    r = compare(old, old, "id", "id")
    assert set(r.old["lineage"]) == {"unchanged"} and list(r.links.old_id) == list(r.links.new_id) == ["u1", "u2"]


def test_part_of_a_layer_moving_does_not_disturb_the_rest():
    old = grid()
    new = {k: (g if n < 60 else shapely.affinity.translate(g, 6, -3)) for n, (k, g) in enumerate(old.items())}
    r = compare(layer(old), layer(new), "id", "id")
    assert r.tolerance.shift == (0, 0) and set(r.old["lineage"][:60]) == {"unchanged"}


def test_every_stacked_unit_keeps_a_link():
    lot = box(0, 0, 10, 10)
    a, b = layer({"u1": lot, "u2": lot}), layer({"u1": lot})
    for old, new in ((a, b), (b, a)):
        k = compare(old, new, "id", "id").links
        assert set(k.old_id) == set(old.id) and set(k.new_id) == set(new.id) and len(k) == 2


def test_edits_in_an_otherwise_identical_layer_are_not_map_error():
    new = grid()
    for c in range(0, 12, 2):       # six neighbour pairs trade a 5% strip
        new[f"p3_{c}"], new[f"p3_{c + 1}"] = box(c * 100, 300, c * 100 + 105, 400), box(c * 100 + 105, 300, c * 100 + 200, 400)
    r = compare(layer(grid()), layer(new), "id", "id")
    assert r.tolerance.value == 0
    assert (r.old["lineage"] == "reshaped").sum() == 12 and (r.old["lineage"] == "unchanged").sum() == 132


def test_ids_match_across_number_and_text_and_missing_ids_never_match():
    a, b, c = box(0, 0, 10, 10), box(20, 0, 30, 10), box(40, 0, 50, 10)
    old, new = layer({"a": a, "b": b, "c": c}), layer({"a": a, "b": b, "c": c})
    old["k"], new["k"] = [1.0, 2.0, np.nan], ["1", " 2", None]
    assert list(compare(old, new, "k", "k").old["lineage"]) == ["unchanged", "unchanged", "renumbered"]


@pytest.mark.parametrize("nudge", [-1e-5, 0, 1e-5])
def test_lot_cut_exactly_in_half_does_not_depend_on_rounding(nudge):
    new = {"m": box(0, 0, 15 + nudge, 10), "rest": box(15 + nudge, 0, 20, 10)}
    r = compare(layer({"a": box(0, 0, 10, 10), "b": box(10, 0, 20, 10)}), layer(new), "id", "id")
    assert set(r.old["lineage"]) == {"redrawn"}


def test_lot_on_top_of_another_does_not_disturb_it():
    old = {"land": box(0, 0, 10, 10), "air": box(2, 2, 5, 5)}
    r = compare(layer(old), layer({"land": box(0, 0, 10, 10), "air2": box(2, 2, 5, 5)}), "id", "id")
    assert labels(r.old) == {"land": "unchanged", "air": "renumbered"}


def test_sloppy_redraw_is_unchanged_but_real_move_is_found():
    old, new = grid(), grid()
    new["p5_5"], new["p5_6"] = box(500, 500, 620, 600), box(620, 500, 700, 600)
    r = compare(layer(old), layer(redraw(new, 1.0)), "id", "id")
    got = labels(r.old)
    assert r.tolerance.source == "auto"
    assert got.pop("p5_5") == got.pop("p5_6") == "reshaped"
    assert np.mean([v == "unchanged" for v in got.values()]) > 0.97


def test_whole_layer_shift_is_measured_and_removed():
    r = compare(layer(grid()), layer(redraw(grid(), 0.5, shift=(6, -3))), "id", "id")
    assert r.tolerance.shift == pytest.approx((6, -3), abs=0.3)
    assert (r.old["lineage"] == "unchanged").mean() > 0.97


def test_shift_is_removed_when_the_user_sets_the_tolerance():
    r = compare(layer(grid()), layer(redraw(grid(), 0.5, shift=(6, -3))), "id", "id", tolerance=2)
    assert (r.old["lineage"] == "unchanged").mean() > 0.97


def test_says_unsure_when_error_could_hide_a_change():
    r = compare(layer(grid()), layer(redraw(grid(), 6.0)), "id", "id")
    assert (r.old["lineage"] == "unsure").mean() > 0.8


def test_too_few_pairs_is_reported():
    r = compare(layer({"a": box(0, 0, 10, 10)}), layer({"a": box(0, 0, 10, 11)}), "id", "id")
    assert r.tolerance.source == "too few pairs"
    assert labels(r.old) == {"a": "reshaped"}


def test_user_tolerance():
    r = compare(layer({"a": box(0, 0, 100, 100)}), layer({"a": box(0, 0, 100, 102)}), "id", "id", tolerance=3)
    assert labels(r.old) == {"a": "unchanged"}


def test_latitude_longitude_input_and_mixed_crs():
    old, new = layer(BASIC_OLD), layer(BASIC_NEW)
    want = labels(compare(old, new, "id", "id").old)
    assert labels(compare(old.to_crs(4326), new.to_crs(4326), "id", "id").old) == want


def test_inputs_are_not_modified_and_rows_are_kept():
    old, new = layer(BASIC_OLD), layer(BASIC_NEW)
    before = old.copy()
    r = compare(old, new, "id", "id")
    assert_geodataframe_equal(old, before)
    assert len(r.old) == len(old) and len(r.new) == len(new) and r.old.crs == old.crs


@pytest.mark.parametrize("bad, msg", [
    (lambda g: g.set_crs(None, allow_override=True), "coordinate system"),
    (lambda g: g.assign(geometry=[Point(0, 0)] * len(g)), "only polygons"),
    (lambda g: g.assign(geometry=[None] + list(g.geometry[1:])), "no geometry"),
])
def test_bad_layers_get_a_clear_message(bad, msg):
    with pytest.raises(ValueError, match=msg):
        compare(bad(layer(BASIC_OLD)), layer(BASIC_NEW))


def test_users_own_columns_are_kept():
    old = layer(BASIC_OLD)
    old["group"], old["area"] = "mine", 7
    r = compare(old, layer(BASIC_NEW), "id", "id")
    assert set(r.old["group"]) == {"mine"} and set(r.old["area"]) == {7}


def test_replacing_a_result_column_warns():
    old = layer(BASIC_OLD)
    old["Lineage"] = "mine"
    with pytest.warns(UserWarning, match="Lineage"):
        r = compare(old, layer(BASIC_NEW), "id", "id")
    assert "Lineage" not in r.old and "Lineage" in old


def test_broken_shapes_are_repaired():
    spike = shapely.Polygon([(0, 0), (0, 10), (10, 10), (10, 5), (15, 5), (10, 5), (10, 0)])      # repairs to polygon + line
    bowtie = shapely.Polygon([(20, 0), (30, 10), (30, 0), (20, 10)])
    r = compare(layer({"a": spike, "b": bowtie}), layer({"a": box(0, 0, 10, 10), "b": bowtie}), "id", "id")
    assert labels(r.old) == {"a": "unchanged", "b": "unchanged"}


def test_printing_the_result_explains_it():
    text = str(compare(layer(BASIC_OLD), layer(BASIC_NEW), "id", "id"))
    assert "split" in text and "Too few shapes" in text


def test_bad_settings():
    a, b = layer(BASIC_OLD), layer(BASIC_NEW)
    with pytest.raises(KeyError):
        compare(a, b, "nope", "id")
    with pytest.raises(ValueError, match="both layers"):
        compare(a, b, "id")
    with pytest.raises(ValueError, match="old layer is empty"):
        compare(a[:0].to_crs(4326), b)
    with pytest.raises(ValueError):
        compare(a, b, tolerance="high")
    with pytest.raises(ValueError, match="share"):
        compare(a, b, min_change=5)


def test_command_line(tmp_path, capsys):
    old, new, out = tmp_path / "old.gpkg", tmp_path / "new.gpkg", tmp_path / "out.gpkg"
    layer(BASIC_OLD).to_file(old), layer(BASIC_NEW).to_file(new)
    args = [str(old), str(new), "-o", str(out), "--id-old", "id", "--links-csv", str(tmp_path / "links.csv")]
    assert main(args) == 0
    assert "split" in capsys.readouterr().out
    assert set(gpd.list_layers(out)["name"]) == {"old", "new", "links"}
    assert labels(gpd.read_file(out, layer="old"))["parent"] == "split"
    assert main(args) == 2 and "already exists" in capsys.readouterr().err
    assert main([*args, "--overwrite"]) == 0
    assert main([str(old), str(new), "-o", str(old), "--overwrite"]) == 2 and old.exists()


def test_command_line_never_loses_data(tmp_path, capsys):
    old, new, out = tmp_path / "old.gpkg", tmp_path / "new.gpkg", tmp_path / "project.gpkg"
    layer(BASIC_OLD).to_file(old), layer(BASIC_NEW).to_file(new), layer(BASIC_OLD).to_file(out, layer="roads")
    run = lambda *more: main([str(old), str(new), "--id-old", "id", *more])
    assert run("-o", str(out), "--overwrite") == 2 and "roads" in capsys.readouterr().err
    assert list(gpd.list_layers(out)["name"]) == ["roads"]
    assert run("-o", str(tmp_path / "missing" / "x.gpkg")) == 2 and "does not exist" in capsys.readouterr().err
    assert main([str(old), str(new), "--id-new", "id", "-o", str(tmp_path / "y.gpkg")]) == 2
    good = tmp_path / "good.gpkg"
    assert run("-o", str(good)) == 0
    before = good.read_bytes()
    layer(BASIC_OLD).assign(fid="text").to_file(tmp_path / "bad.geojson")
    main([str(tmp_path / "bad.geojson"), str(new), "-o", str(good), "--overwrite"])
    assert good.exists() and (good.read_bytes() == before or "links" in set(gpd.list_layers(good)["name"]))
    assert not list(tmp_path.glob("*.partial*"))
