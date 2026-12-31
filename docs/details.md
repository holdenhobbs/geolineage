# geolineage: details

## The links table

One row for each old shape and new shape that overlap.

| Column | Meaning |
|---|---|
| `old_id`, `new_id` | the two shapes |
| `share_old` | how much of the old shape lies in the new one (0 to 1) |
| `share_new` | how much of the new shape lies in the old one |
| `main_link` | the links that decided the label |
| `stack_old`, `stack_new` | how many records share the shape at each end, such as condo units |

To carry a number such as population from old shapes to new ones, multiply it by `share_old`, divide by `stack_new`, and add up the results for each `new_id`. This assumes the number is spread evenly across the shape.

In ArcGIS Pro, `old_oid` and `new_oid` are the object IDs in the labeled copies, not in your original layers.

## Extra columns in the labeled layers

`lineage_group` is the same for all shapes in one change, such as an old parcel and the three it was split into.

`hidden_pct` is the largest change, as a percent of the shape, that map error could be hiding.

## Is it a real change, or just a sloppy redraw?

The same boundary drawn twice never matches exactly. A redraw leaves thin slivers; a real change leaves a thick strip. When one shape matches one shape, geolineage measures how thick the mismatches usually are across the layer. It says `reshaped` only if this one is more than twice as thick and covers at least 1% of the shape. If the whole layer has shifted a little, it removes the shift first.

This needs at least 30 matched shapes. With fewer, every difference of 1% or more counts as real, unless you set the thickness yourself with `tolerance`. You can change the 1% with `min_change`.

## How accurate is it?

**Splits and merges.** For San Francisco parcels from 2010 to 2020, it exactly matched 134 of 138 splits and 138 of 139 merges in the city's project records. Both years come from the same base map, so this does not test sloppy redrawing. For census tracts, it found the same main links as the Census Bureau in all four states below.

**Moved boundaries.** Census tracts really were redrawn between 2010 and 2020. This table covers tracts that stayed one tract, checked against the Census Bureau's own comparison. The method was tuned on Texas and then scored on the other states.

| State | Unchanged tracts labeled correctly | Moves of 1% or more found | Moves of 10% or more missed |
|---|---|---|---|
| Colorado | 98% of 499 | 76% of 180 | 0 of 12 |
| Georgia | 99% of 662 | 85% of 153 | 0 of 14 |
| Ohio | 97% of 1,557 | 90% of 274 | 0 of 24 |
| Texas (tuning) | 98% of 2,272 | 83% of 491 | 0 of 46 |

The scripts in [validation](../validation) download the data and reproduce these numbers.

## Limits

- Small boundary moves can be missed, as the table shows.
- Even a tiny sliver counts as a split if it is its own polygon in the new layer.
- A whole-layer shift of more than about half a shape's width cannot be detected, and shapes will be matched to their neighbors.
- It uses one error estimate for the whole layer, so a layer that is careful in town and rough in the country will be judged unevenly.
- It has not been tested on parcels that were fully redrawn between versions. On rough maps, expect many narrow lots to be `unsure`.
- IDs must be written the same way in both layers: `8031` and `08031` are different.
- The ArcGIS Pro tool was tested in version 3.7 with an Advanced license. It uses only basic tools, but has not been tried with a Basic license.
