"""CLI tests. The tank-check command reads a JSON file, so these use tmp_path."""

from __future__ import annotations

import json

from tankwise.cli import main


def _write(tmp_path, data):
    path = tmp_path / "inspection.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_tank_check_json_mode(tmp_path, capsys):
    path = _write(
        tmp_path,
        {
            "inlet_mesh": 1.0,
            "overflow_mesh": 0.5,
            "outlet_mesh": 1.0,
            "lid_opening": 0.0,
            "inlet_pipe_gap": 0.0,
            "first_flush_screened": True,
        },
    )
    code = main(["--tank-check", path, "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["risk"]["score"] == 0
    assert payload["risk"]["level"] == "low"
    assert len(payload["points"]) == 6


def test_tank_check_table_mode(tmp_path, capsys):
    path = _write(tmp_path, {"inlet_mesh": 2.0, "first_flush_screened": False})
    code = main(["--tank-check", path])
    captured = capsys.readouterr()
    assert code == 0
    assert "Lid opening" in captured.out
    assert "Risk" in captured.out
    assert "High risk" in captured.out


def test_tank_check_unknown_key(tmp_path, capsys):
    path = _write(tmp_path, {"inlet_mesh": 1.0, "spill_pipe": 0.0})
    code = main(["--tank-check", path, "--json"])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err


def test_tank_check_missing_file(capsys):
    code = main(["--tank-check", "no-such-file.json", "--json"])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err


def test_tank_check_negative_value(tmp_path, capsys):
    path = _write(tmp_path, {"inlet_mesh": -1.0})
    code = main(["--tank-check", path, "--json"])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err


def test_tank_check_non_boolean_flush(tmp_path, capsys):
    path = _write(tmp_path, {"first_flush_screened": "yes"})
    code = main(["--tank-check", path, "--json"])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err