"""ICON-D2 open data (since late 2026) is on the native icosahedral grid: nearest cell comes from registered CLAT/CLON."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo.extract import register_grid, _nearest_unstructured, UNSTRUCTURED


def test_nearest_cell_on_registered_unstructured_grid():
    lats = [45.0, 46.08, 46.0, 47.5]; lons = [6.0, 7.21, 7.5, 8.5]
    register_grid(lats, lons)
    try:
        pts = [{"lat": 46.0794, "lon": 7.2111}, {"lat": 47.4, "lon": 8.6}]
        assert _nearest_unstructured(4, pts) == [1, 3]
    finally:
        UNSTRUCTURED.pop(4, None)


def test_unregistered_grid_fails_loudly():
    try:
        _nearest_unstructured(123, [{"lat": 46, "lon": 7}])
    except RuntimeError as e:
        assert "no registered coordinates" in str(e)
    else:
        raise AssertionError("expected RuntimeError")
