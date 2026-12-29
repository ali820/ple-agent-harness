"""Unit tests for deliverable path extraction and programmatic audit (offline, no API needed)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import deliverables as d  # noqa: E402


def test_extract_paths() -> None:
    text = "Save the IFC model to /app/files/submission/model.ifc and the archive at /filesystem/bid/output/submission.zip."
    found = d.extract_candidate_paths(text, "/app")
    assert "/app/files/submission/model.ifc" in found
    assert "/filesystem/bid/output/submission.zip" in found


def test_audit_zip_and_missing() -> None:
    with tempfile.TemporaryDirectory() as td:
        zp = Path(td) / "test.zip"
        import zipfile
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("readme.txt", "hello engineering")
        out = subprocess.check_output(
            [sys.executable, "-c", d.AUDIT_SCRIPT, json.dumps([str(zp), str(Path(td) / "nope.json")]), td],
            text=True,
        )
        js = json.loads(out.split("===AUDIT_JSON===")[1].strip())
        summary, missing = d.format_audit_summary(js)
        assert str(zp) not in missing
        assert js[str(zp)]["zip_ok"] is True
        assert missing == [str(Path(td) / "nope.json")]
        assert "EXISTS" in summary and "MISSING" in summary


if __name__ == "__main__":
    test_extract_paths()
    test_audit_zip_and_missing()
    print("All deliverables unit tests passed.")
