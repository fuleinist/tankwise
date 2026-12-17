"""Mosquito risk assessment for a rainwater tank.

The engine scores six physical points where mosquitoes can enter a tank or
breed in it: three mesh screens (inlet, overflow, outlet), the lid opening,
the inlet pipe gap, and the first-flush screen. Each point is read, scored,
and turned into an ordered fix with an estimated AUD part cost.

The assess() report has this shape:

    points         list of six dicts in POINT_KEYS order, each with
                   id, label, status, value, reading, unit, reason
    risk           {level, score, headline, counts: {pass, warn, fail, unknown}}
    fixes          one entry per non-pass point, ordered fail first, then
                   warn, then unknown (point order inside a group); each fix
                   carries its parts, their summed cost band and a difficulty
    parts          only the parts used by fixes, deduped and sorted by name,
                   each with a size, a note and the point ids that need it
    total_cost_aud {low, high} summed over unique parts, so a sheet shared
                   by two fixes is counted once
    mesh_gauge     four rows {max_mm, verdict, text} in plain words
    assumptions    list of strings
    sources        list of {name, publisher, url, note} dicts

No network access. Pure standard library.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MESH_PASS_MM = 1.0
MESH_FAIL_ABOVE_MM = 1.5
GAP_FAIL_ABOVE_MM = 1.0
POINT_COUNT = 6

POINT_KEYS = (
    "inlet_mesh",
    "overflow_mesh",
    "outlet_mesh",
    "lid_opening",
    "inlet_pipe_gap",
    "first_flush_screened",
)

POINT_LABELS = {
    "inlet_mesh": "Inlet mesh",
    "overflow_mesh": "Overflow mesh",
    "outlet_mesh": "Outlet mesh",
    "lid_opening": "Lid opening",
    "inlet_pipe_gap": "Inlet pipe gap",
    "first_flush_screened": "First flush screen",
}

MESH_KEYS = ("inlet_mesh", "overflow_mesh", "outlet_mesh")
GAP_KEYS = ("lid_opening", "inlet_pipe_gap")

PARTS_CATALOG = {
    "mesh_1_0_sheet": {
        "name": "1.0 mm insect mesh sheet",
        "size": "1.0 mm aperture, 1 m x 1 m sheet",
        "note": "Cut to size, fix over the opening and secure with cable ties. Outdoor rated.",
        "cost_aud": [15.0, 25.0],
    },
    "mesh_clips": {
        "name": "Mesh retaining clips",
        "size": "pack of 10",
        "note": "Hold the mesh edge without tearing it.",
        "cost_aud": [5.0, 10.0],
    },
    "overflow_cowl": {
        "name": "Overflow cowl / vermin guard",
        "size": "90 mm",
        "note": "Slides over the overflow pipe. Outdoor rated.",
        "cost_aud": [15.0, 30.0],
    },
    "foam_strip": {
        "name": "Self-expanding foam strip",
        "size": "10 mm x 5 m roll",
        "note": "Fill gaps around lids and trim flush once cured.",
        "cost_aud": [5.0, 10.0],
    },
    "silicone": {
        "name": "Neutral-cure silicone sealant",
        "size": "300 mL cartridge",
        "note": "Seal gaps around pipes. Weatherproof and paintable.",
        "cost_aud": [8.0, 15.0],
    },
    "first_flush_cap": {
        "name": "First flush diverter cap kit",
        "size": "matches diverter, e.g. 90 mm",
        "note": "Adds a screen cap over the inlet. No tools needed.",
        "cost_aud": [15.0, 30.0],
    },
}

MESH_GAUGE = [
    {"max_mm": 0.5, "verdict": "pass", "text": "Below 1.0 mm: blocks mosquitoes."},
    {"max_mm": 1.0, "verdict": "pass", "text": "At 1.0 mm: blocks mosquitoes and passes rain."},
    {"max_mm": 1.5, "verdict": "warn", "text": "At 1.5 mm: marginal; small mosquitoes may push through."},
    {"max_mm": 2.0, "verdict": "fail", "text": "At 2.0 mm: mosquitoes pass through freely."},
]

ASSUMPTIONS = [
    "Mosquitoes breed in any water-filled container with an opening above about 1 mm.",
    "A 1.0 mm mesh is the smallest aperture that blocks adult mosquitoes while passing rain.",
    "Gaps above 1.0 mm around lids and pipes are treated as open access.",
    "Unknown readings are scored as half a fail each and count toward the risk score.",
    "Part costs are Australian retail estimates, not quotes.",
]

SOURCES = [
    {
        "name": "Mosquito prevention and control",
        "publisher": "NSW Health",
        "url": "https://www.health.nsw.gov.au/environment/pests/vector/Pages/default.aspx",
        "note": "State health guidance on vector control, including mesh aperture guidance for screens.",
    },
    {
        "name": "Rainwater tanks and mosquito safety",
        "publisher": "Queensland Health",
        "url": "https://www.health.qld.gov.au",
        "note": "State health guidance on tank mosquito proofing and mesh aperture.",
    },
    {
        "name": "AS/NZS 4766 public summary",
        "publisher": "Standards Australia",
        "url": "https://www.standards.org.au",
        "note": "Public summary of AS/NZS 4766. The full standard is paid; the summary is public.",
    },
    {
        "name": "Insect bites and stings",
        "publisher": "healthdirect",
        "url": "https://www.healthdirect.gov.au/insect-bites-and-stings",
        "note": "Consumer guidance on bite care if you are bitten.",
    },
]


class InspectionError(ValueError):
    """Raised when an inspection payload fails validation."""


@dataclass(frozen=True)
class Inspection:
    inlet_mesh: float | None = None
    overflow_mesh: float | None = None
    outlet_mesh: float | None = None
    lid_opening: float | None = None
    inlet_pipe_gap: float | None = None
    first_flush_screened: bool | None = None


def _mesh_status(mm: float | None) -> str:
    if mm is None:
        return "unknown"
    if mm <= 0:
        return "fail"
    if mm <= MESH_PASS_MM:
        return "pass"
    if mm <= MESH_FAIL_ABOVE_MM:
        return "warn"
    return "fail"


def _gap_status(mm: float | None) -> str:
    if mm is None:
        return "unknown"
    if mm <= 0:
        return "pass"
    if mm <= GAP_FAIL_ABOVE_MM:
        return "warn"
    return "fail"


def _flush_status(value: bool | None) -> str:
    if value is None:
        return "unknown"
    return "pass" if value else "fail"


def _mesh_reading(mm: float | None) -> str:
    if mm is None:
        return "not checked"
    if mm <= 0:
        return "no mesh"
    return f"{mm:.1f} mm"


def _gap_reading(mm: float | None) -> str:
    if mm is None:
        return "not checked"
    if mm <= 0:
        return "sealed"
    return f"{mm:.1f} mm"


def _flush_reading(value: bool | None) -> str:
    if value is None:
        return "not checked"
    return "screen fitted" if value else "open or absent"


def _reason_for(key: str, value, status: str) -> str:
    """One short sentence stating the rule that produced the status."""
    if value is None:
        return "Not checked."
    if key in MESH_KEYS:
        if value <= 0:
            return "No mesh, so mosquitoes can enter."
        if status == "pass":
            return "Aperture is 1.0 mm or smaller, so mosquitoes cannot pass."
        if status == "warn":
            return "Aperture is over 1.0 mm but at most 1.5 mm; small mosquitoes may pass."
        return "Aperture is over 1.5 mm, so mosquitoes can pass."
    if key in GAP_KEYS:
        if value <= 0:
            return "Gap is sealed, so mosquitoes cannot pass."
        if status == "warn":
            return f"{value:.1f} mm gap is small but not sealed."
        return "Gap is over 1.0 mm, so mosquitoes can pass."
    if value:
        return "The first flush inlet is screened."
    return "No screen on the first flush inlet, so mosquitoes can enter."


def parse_inspection(data: object) -> Inspection:
    """Validate a raw JSON object and build an Inspection."""
    if not isinstance(data, dict):
        raise InspectionError("inspection must be a JSON object")

    unknown = sorted(set(data) - set(POINT_KEYS))
    if unknown:
        raise InspectionError(f"unknown key(s): {', '.join(unknown)}")

    values: dict = {}
    for key in MESH_KEYS + GAP_KEYS:
        value = data.get(key)
        if value is None:
            values[key] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InspectionError(f"{key} must be a number of millimetres or null")
        if value < 0:
            raise InspectionError(f"{key} must not be negative")
        values[key] = float(value)

    flush = data.get("first_flush_screened")
    if flush is not None and not isinstance(flush, bool):
        raise InspectionError("first_flush_screened must be true, false, or null")
    values["first_flush_screened"] = flush

    return Inspection(**values)


def load_inspection(path: str | Path) -> Inspection:
    """Read an inspection JSON file from disk and validate it."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InspectionError(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InspectionError(f"invalid JSON in {path}: {exc}") from exc
    return parse_inspection(data)


def _status_for(key: str, inspection: Inspection) -> str:
    value = getattr(inspection, key)
    if key in MESH_KEYS:
        return _mesh_status(value)
    if key in GAP_KEYS:
        return _gap_status(value)
    return _flush_status(value)


def _reading_for(key: str, inspection: Inspection) -> str:
    value = getattr(inspection, key)
    if key in MESH_KEYS:
        return _mesh_reading(value)
    if key in GAP_KEYS:
        return _gap_reading(value)
    return _flush_reading(value)


def _unit_for(key: str, value) -> str | None:
    if value is None:
        return None
    return "bool" if key == "first_flush_screened" else "mm"


_FIX_TEMPLATES = {
    "inlet_mesh": {
        "fail": {
            "title": "Fit mesh over the inlet",
            "action": "Fit 1.0 mm insect mesh over the inlet and secure it with cable ties.",
            "parts": ["mesh_1_0_sheet", "mesh_clips"],
            "difficulty": "cable ties",
        },
        "warn": {
            "title": "Replace the inlet mesh",
            "action": "Replace the coarse inlet mesh with 1.0 mm insect mesh.",
            "parts": ["mesh_1_0_sheet", "mesh_clips"],
            "difficulty": "cable ties",
        },
    },
    "overflow_mesh": {
        "fail": {
            "title": "Cowl the overflow",
            "action": "Fit an overflow cowl or vermin guard over the overflow pipe.",
            "parts": ["overflow_cowl"],
            "difficulty": "cable ties",
        },
        "warn": {
            "title": "Replace the overflow mesh",
            "action": "Replace the coarse overflow mesh with a 1.0 mm cowl or mesh.",
            "parts": ["overflow_cowl"],
            "difficulty": "cable ties",
        },
    },
    "outlet_mesh": {
        "fail": {
            "title": "Fit mesh over the outlet",
            "action": "Fit 1.0 mm insect mesh over the outlet and secure it with cable ties.",
            "parts": ["mesh_1_0_sheet", "mesh_clips"],
            "difficulty": "cable ties",
        },
        "warn": {
            "title": "Replace the outlet mesh",
            "action": "Replace the coarse outlet mesh with 1.0 mm insect mesh.",
            "parts": ["mesh_1_0_sheet", "mesh_clips"],
            "difficulty": "cable ties",
        },
    },
    "lid_opening": {
        "fail": {
            "title": "Seal the lid gap",
            "action": "Seal the lid gap with foam strip and silicone.",
            "parts": ["foam_strip", "silicone"],
            "difficulty": "sealant",
        },
        "warn": {
            "title": "Seal the lid gap",
            "action": "Seal the gap around the lid with a foam strip.",
            "parts": ["foam_strip"],
            "difficulty": "no tools",
        },
    },
    "inlet_pipe_gap": {
        "fail": {
            "title": "Seal the pipe gap",
            "action": "Seal the gap around the inlet pipe with neutral-cure silicone.",
            "parts": ["silicone"],
            "difficulty": "sealant",
        },
        "warn": {
            "title": "Seal the pipe gap",
            "action": "Seal the gap around the inlet pipe with neutral-cure silicone.",
            "parts": ["silicone"],
            "difficulty": "sealant",
        },
    },
    "first_flush_screened": {
        "fail": {
            "title": "Screen the first flush",
            "action": "Fit a first flush cap or screen over the inlet downpipe.",
            "parts": ["first_flush_cap"],
            "difficulty": "no tools",
        },
    },
}


def _unknown_fix(key: str) -> dict:
    """A fix for a point that was not checked: measure it first."""
    label = POINT_LABELS[key].lower()
    if key in MESH_KEYS:
        action = "Measure the mesh aperture and enter the reading."
    elif key in GAP_KEYS:
        action = "Measure the gap and enter the reading."
    else:
        action = "Check whether a screen is fitted and enter the reading."
    return {
        "point": key,
        "status": "unknown",
        "title": f"Check the {label}",
        "action": action,
        "part_ids": [],
        "difficulty": "no tools",
    }


def assess(inspection: Inspection) -> dict:
    """Score an inspection and build the full report contract."""
    points: list[dict] = []
    for key in POINT_KEYS:
        value = getattr(inspection, key)
        status = _status_for(key, inspection)
        points.append(
            {
                "id": key,
                "label": POINT_LABELS[key],
                "status": status,
                "value": value,
                "reading": _reading_for(key, inspection),
                "unit": _unit_for(key, value),
                "reason": _reason_for(key, value, status),
            }
        )

    statuses = [point["status"] for point in points]
    passes = statuses.count("pass")
    fails = statuses.count("fail")
    warns = statuses.count("warn")
    unknowns = statuses.count("unknown")

    score = round(100 * (2 * fails + warns + 0.5 * unknowns) / (2 * POINT_COUNT))
    if fails:
        level = "high"
    elif warns or unknowns:
        level = "moderate"
    else:
        level = "low"

    # Fixes are ordered fail first, then warn, then unknown; point order
    # inside each group. Unknown points get a "check it" fix with no parts.
    specs: list[dict] = []
    for group in ("fail", "warn", "unknown"):
        for point in points:
            if point["status"] != group:
                continue
            key = point["id"]
            if group == "unknown":
                specs.append(_unknown_fix(key))
            else:
                template = _FIX_TEMPLATES[key][group]
                specs.append(
                    {
                        "point": key,
                        "status": group,
                        "title": template["title"],
                        "action": template["action"],
                        "part_ids": list(template["parts"]),
                        "difficulty": template["difficulty"],
                    }
                )

    # Headline strings keep their original wording.
    if level == "high":
        headline = f"High risk: {len(specs)} of {POINT_COUNT} points need a fix."
    elif level == "moderate":
        headline = f"Moderate risk: {warns + unknowns} of {POINT_COUNT} points need attention."
    else:
        headline = f"Low risk: all {POINT_COUNT} points pass."

    # Parts used by fixes only, deduped and sorted by name. A part shared by
    # two fixes appears once and lists both point ids.
    needed: dict[str, list[str]] = {}
    for spec in specs:
        for part_id in spec["part_ids"]:
            needed.setdefault(part_id, []).append(spec["point"])

    parts: list[dict] = []
    for part_id in sorted(needed, key=lambda pid: PARTS_CATALOG[pid]["name"]):
        detail = PARTS_CATALOG[part_id]
        lo, hi = detail["cost_aud"]
        parts.append(
            {
                "id": part_id,
                "name": detail["name"],
                "size": detail["size"],
                "note": detail["note"],
                "cost_low_aud": lo,
                "cost_high_aud": hi,
                "points": sorted(set(needed[part_id]), key=POINT_KEYS.index),
            }
        )
    part_by_id = {part["id"]: part for part in parts}

    fixes: list[dict] = []
    for index, spec in enumerate(specs, start=1):
        fix_parts = [part_by_id[pid] for pid in spec["part_ids"]]
        fixes.append(
            {
                "point": spec["point"],
                "priority": index,
                "status": spec["status"],
                "title": spec["title"],
                "action": spec["action"],
                "parts": fix_parts,
                "cost_low_aud": sum(part["cost_low_aud"] for part in fix_parts),
                "cost_high_aud": sum(part["cost_high_aud"] for part in fix_parts),
                "difficulty": spec["difficulty"],
            }
        )

    # Unique parts only: a sheet shared by two fixes is counted once.
    total_low = float(sum(part["cost_low_aud"] for part in parts))
    total_high = float(sum(part["cost_high_aud"] for part in parts))

    return {
        "points": points,
        "risk": {
            "level": level,
            "score": score,
            "headline": headline,
            "counts": {"pass": passes, "warn": warns, "fail": fails, "unknown": unknowns},
        },
        "fixes": fixes,
        "parts": parts,
        "total_cost_aud": {"low": total_low, "high": total_high},
        "mesh_gauge": [dict(row) for row in MESH_GAUGE],
        "assumptions": list(ASSUMPTIONS),
        "sources": [dict(source) for source in SOURCES],
    }