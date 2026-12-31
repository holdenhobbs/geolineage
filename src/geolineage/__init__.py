"""geolineage: what happened to each polygon between two versions of a layer?"""
from .engine import LABELS, Tolerance

__version__ = "0.1.0"
__all__ = ["compare", "Lineage", "Tolerance", "LABELS", "__version__"]


def __getattr__(name):
    # Loaded on first use, so the engine works where GeoPandas is not installed (ArcGIS Pro).
    if name in ("compare", "Lineage"):
        from . import core
        return getattr(core, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
