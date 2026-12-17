"""Unit tests for the mosquito risk engine. Pure logic, no network, no temp files."""

from __future__ import annotations

import pytest

from tankwise.mosquito import (
    PARTS_CATALOG,
    POINT_KEYS,
    Inspection,
    InspectionError,
    assess,
    parse_inspection,
)


def _point(report: dict, point_id: str) -> dict:
    return next(p for p in report["points"] if p["id"] == point_id)


def test_all_pass_scores_zero():
    inspection = Inspection(
        inlet_mesh=1.0,
        overflow_mesh=0.5,
        outlet_mesh=1.0,
        lid_opening=0.0,
        inlet_pipe_gap=0.0,
        first_flush_screened=True,
    )
    report = assess(inspection)
    assert report["risk"]["score"] == 0
    assert report["risk"]["level"] == "low"
    assert report["risk"]["headline"] == "Low risk: all 6 points pass."
    assert report["risk"]["counts"] == {"pass": 6, "warn": 0, "fail": 0, "unknown": 0}
    assert report["fixes"] == []
    assert report["parts"] == []
    assert report["total_cost_aud"] == {"low": 0.0, "high": 0.0}


def test_all_unknown_scores_25_moderate():
    report = assess(Inspection())
    assert report["risk"]["score"] == 25
    assert report["risk"]["level"] == "moderate"
    assert report["risk"]["counts"] == {"pass": 0, "warn": 0, "fail": 0, "unknown": 6}
    assert len(report["fixes"]) == 6
    assert all(fix["parts"] == [] for fix in report["fixes"])
    assert all(fix["cost_low_aud"] == 0 and fix["cost_high_aud"] == 0 for fix in report["fixes"])
    assert report["total_cost_aud"] == {"low": 0.0, "high": 0.0}


def test_all_fail_scores_100_high():
    inspection = Inspection(
        inlet_mesh=0.0,
        overflow_mesh=0.0,
        outlet_mesh=2.0,
        lid_opening=2.0,
        inlet_pipe_gap=1.5,
        first_flush_screened=False,
    )
    report = assess(inspection)
    assert report["risk"]["score"] == 100
    assert report["risk"]["level"] == "high"
    assert report["risk"]["headline"] == "High risk: 6 of 6 points need a fix."
    assert report["risk"]["counts"] == {"pass": 0, "warn": 0, "fail": 6, "unknown": 0}
    assert len(report["fixes"]) == 6
    assert [fix["priority"] for fix in report["fixes"]] == [1, 2, 3, 4, 5, 6]


def test_points_list_order_and_shape():
    report = assess(Inspection())
    assert [point["id"] for point in report["points"]] == list(POINT_KEYS)
    for point in report["points"]:
        assert set(point) == {"id", "label", "status", "value", "reading", "unit", "reason"}
        assert point["status"] in ("pass", "warn", "fail", "unknown")
        assert point["value"] is None
        assert point["unit"] is None
        assert point["reading"] == "not checked"
        assert point["reason"] == "Not checked."


def test_units_and_values():
    report = assess(Inspection(inlet_mesh=1.0, lid_opening=0.5, first_flush_screened=True))
    assert _point(report, "inlet_mesh")["unit"] == "mm"
    assert _point(report, "inlet_mesh")["value"] == 1.0
    assert _point(report, "lid_opening")["unit"] == "mm"
    assert _point(report, "lid_opening")["value"] == 0.5
    assert _point(report, "first_flush_screened")["unit"] == "bool"
    assert _point(report, "first_flush_screened")["value"] is True


def test_mesh_boundaries():
    cases = [
        (None, "unknown", "not checked"),
        (0.0, "fail", "no mesh"),
        (0.5, "pass", "0.5 mm"),
        (1.0, "pass", "1.0 mm"),
        (1.5, "warn", "1.5 mm"),
        (1.6, "fail", "1.6 mm"),
    ]
    for mm, expected_status, expected_reading in cases:
        report = assess(Inspection(inlet_mesh=mm))
        point = _point(report, "inlet_mesh")
        assert point["status"] == expected_status, mm
        assert point["reading"] == expected_reading, mm


def test_gap_boundaries():
    cases = [
        (None, "unknown", "not checked"),
        (0.0, "pass", "sealed"),
        (0.5, "warn", "0.5 mm"),
        (1.0, "warn", "1.0 mm"),
        (1.1, "fail", "1.1 mm"),
    ]
    for mm, expected_status, expected_reading in cases:
        report = assess(Inspection(lid_opening=mm, inlet_pipe_gap=None))
        report2 = assess(Inspection(inlet_pipe_gap=mm, lid_opening=None))
        assert _point(report, "lid_opening")["status"] == expected_status, mm
        assert _point(report, "lid_opening")["reading"] == expected_reading, mm
        assert _point(report2, "inlet_pipe_gap")["status"] == expected_status, mm
        assert _point(report2, "inlet_pipe_gap")["reading"] == expected_reading, mm


def test_first_flush_readings():
    report_true = assess(Inspection(first_flush_screened=True))
    point = _point(report_true, "first_flush_screened")
    assert point["status"] == "pass"
    assert point["reading"] == "screen fitted"

    report_false = assess(Inspection(first_flush_screened=False))
    point = _point(report_false, "first_flush_screened")
    assert point["status"] == "fail"
    assert point["reading"] == "open or absent"

    report_none = assess(Inspection(first_flush_screened=None))
    point = _point(report_none, "first_flush_screened")
    assert point["status"] == "unknown"
    assert point["reading"] == "not checked"


def test_reasons_state_the_rule():
    report = assess(Inspection(inlet_mesh=2.0, lid_opening=0.5, first_flush_screened=False))
    assert (
        _point(report, "inlet_mesh")["reason"]
        == "Aperture is over 1.5 mm, so mosquitoes can pass."
    )
    assert _point(report, "lid_opening")["reason"] == "0.5 mm gap is small but not sealed."
    assert _point(report, "first_flush_screened")["status"] == "fail"
    unchecked = assess(Inspection())
    assert _point(unchecked, "inlet_mesh")["reason"] == "Not checked."


def test_fixes_ordered_fail_then_warn_then_unknown():
    report = assess(
        Inspection(
            inlet_mesh=1.5,
            overflow_mesh=None,
            outlet_mesh=2.0,
            lid_opening=None,
            inlet_pipe_gap=0.0,
            first_flush_screened=False,
        )
    )
    fixes = report["fixes"]
    assert [fix["point"] for fix in fixes] == [
        "outlet_mesh",
        "first_flush_screened",
        "inlet_mesh",
        "overflow_mesh",
        "lid_opening",
    ]
    assert [fix["status"] for fix in fixes] == ["fail", "fail", "warn", "unknown", "unknown"]
    assert [fix["priority"] for fix in fixes] == [1, 2, 3, 4, 5]


def test_fix_cost_is_sum_of_its_parts():
    report = assess(Inspection(inlet_mesh=0.0))
    fix = next(f for f in report["fixes"] if f["point"] == "inlet_mesh")
    assert fix["parts"]
    assert fix["cost_low_aud"] == sum(p["cost_low_aud"] for p in fix["parts"])
    assert fix["cost_high_aud"] == sum(p["cost_high_aud"] for p in fix["parts"])
    assert fix["cost_low_aud"] > 0


def test_total_cost_counts_unique_parts_once():
    # Two mesh fixes share the same sheet and clips: each part counts once.
    report = assess(Inspection(inlet_mesh=2.0, outlet_mesh=2.0))
    sheet_fixes = [
        fix
        for fix in report["fixes"]
        if any(p["id"] == "mesh_1_0_sheet" for p in fix["parts"])
    ]
    assert len(sheet_fixes) == 2
    # Unique parts: sheet 15-25 + clips 5-10 = 20-35, counted once.
    assert report["total_cost_aud"] == {"low": 20.0, "high": 35.0}


def test_parts_dedupe_and_shape():
    report = assess(Inspection(inlet_mesh=2.0, outlet_mesh=2.0))
    parts = report["parts"]
    ids = [part["id"] for part in parts]
    assert ids.count("mesh_1_0_sheet") == 1
    assert ids.count("mesh_clips") == 1
    names = [part["name"] for part in parts]
    assert names == sorted(names)
    for part in parts:
        assert set(part) == {
            "id",
            "name",
            "size",
            "note",
            "cost_low_aud",
            "cost_high_aud",
            "points",
        }
        assert part["cost_low_aud"] > 0
        assert part["cost_high_aud"] >= part["cost_low_aud"]
        assert part["points"] == ["inlet_mesh", "outlet_mesh"]


def test_mesh_gauge_rows():
    report = assess(Inspection())
    gauge = report["mesh_gauge"]
    assert [row["max_mm"] for row in gauge] == [0.5, 1.0, 1.5, 2.0]
    assert [row["verdict"] for row in gauge] == ["pass", "pass", "warn", "fail"]
    assert all(set(row) == {"max_mm", "verdict", "text"} for row in gauge)
    assert all(row["text"] for row in gauge)


def test_example_inspection_totals():
    data = {
        "inlet_mesh": 2.0,
        "overflow_mesh": 1.0,
        "outlet_mesh": None,
        "lid_opening": 0.5,
        "inlet_pipe_gap": 0.5,
        "first_flush_screened": False,
    }
    report = assess(parse_inspection(data))
    # Unique parts: sheet 15-25 + clips 5-10 + foam 5-10 + silicone 8-15 + cap 15-30
    assert report["total_cost_aud"] == {"low": 48.0, "high": 90.0}
    assert report["risk"]["score"] == 54
    assert report["risk"]["level"] == "high"
    assert len(report["fixes"]) == 5
    assert _point(report, "overflow_mesh")["status"] == "pass"
    assert _point(report, "outlet_mesh")["status"] == "unknown"


def test_parts_catalog_is_complete():
    ids = set(PARTS_CATALOG)
    assert ids == {
        "mesh_1_0_sheet",
        "mesh_clips",
        "overflow_cowl",
        "foam_strip",
        "silicone",
        "first_flush_cap",
    }
    for detail in PARTS_CATALOG.values():
        lo, hi = detail["cost_aud"]
        assert lo > 0 and hi >= lo
        assert detail["name"]
        assert detail["size"]
        assert detail["note"]


def test_parse_accepts_integers_and_nulls():
    inspection = parse_inspection({"inlet_mesh": 1, "first_flush_screened": None})
    assert inspection.inlet_mesh == 1.0
    assert inspection.first_flush_screened is None


def test_parse_rejects_non_object():
    with pytest.raises(InspectionError):
        parse_inspection([1, 2, 3])


def test_parse_rejects_unknown_key():
    with pytest.raises(InspectionError, match="unknown key"):
        parse_inspection({"inlet_mesh": 1.0, "spill_pipe": 0.0})


def test_parse_rejects_negative_mesh():
    with pytest.raises(InspectionError, match="negative"):
        parse_inspection({"inlet_mesh": -0.5})


def test_parse_rejects_negative_gap():
    with pytest.raises(InspectionError, match="negative"):
        parse_inspection({"lid_opening": -1.0})


def test_parse_rejects_non_boolean_flush():
    with pytest.raises(InspectionError, match="first_flush_screened"):
        parse_inspection({"first_flush_screened": "yes"})


def test_parse_rejects_boolean_as_mesh():
    with pytest.raises(InspectionError, match="inlet_mesh"):
        parse_inspection({"inlet_mesh": True})


def test_parse_rejects_string_mesh():
    with pytest.raises(InspectionError, match="inlet_mesh"):
        parse_inspection({"inlet_mesh": "1.0"})


def test_assumptions_and_sources_present():
    report = assess(Inspection())
    assert len(report["assumptions"]) >= 3
    assert len(report["sources"]) >= 1
    for source in report["sources"]:
        assert set(source) == {"name", "publisher", "url", "note"}
        assert source["url"].startswith("https://")