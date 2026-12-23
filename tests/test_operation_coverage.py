"""Coverage gate: every operation in info.json needs its input and output models, a mock that validates
against the output model (a live capture, or synthetic and listed in fixtures/registry.py), an error
mock, and at least one offline test that calls it.

Status-class error mocks (400, 401, 403, 404, 429) are required once for the connector. The 429 is
synthetic (fixtures/registry.py); the others are live captures.

The sanitation checks keep tenant, subscription and workspace identifiers out of tracked files and
keep dashes out of connector sources (FortiSOAR loads sources as latin-1).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fixtures.registry import SYNTHETIC_OPS, SYNTHETIC_STATUS  # noqa: E402
from typed import OPERATION_MODELS  # noqa: E402

INFO = json.loads((REPO / "info.json").read_text())
OPS = [o["operation"] for o in INFO["operations"]]
LIVE = REPO / "fixtures" / "live"
SYNTH = REPO / "fixtures" / "synthetic"
REQUIRED_STATUS = ("400", "401", "403", "404", "429")
GUID = re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
ZERO_GUID = "00000000-0000-0000-0000-000000000000"
#: documented API versions and the placeholder date (not capture dates)
ALLOWED_DATES = {"2022-10-01", "2000-01-01", "2020-08-01", "2022-10-27"}


def _test_text() -> str:
    return "\n".join(p.read_text() for p in (REPO / "tests").glob("test_*.py")
                     if p.name != "test_operation_coverage.py")


def _mock_path(op: str) -> Path:
    if op in SYNTHETIC_OPS:
        return SYNTH / (op + ".json")
    return LIVE / (op + ".json")


_SKIP_PARTS = {".git", ".venv", "dist", "fixtures", "images", "__pycache__", ".pytest_cache", "la-captures"}


def _repo_files():
    """Files that ship in or sit beside the connector, without the venv, git data, captures and caches."""
    for path in REPO.rglob("*"):
        if not path.is_file():
            continue
        parts = set(path.relative_to(REPO).parts)
        if parts & _SKIP_PARTS:
            continue
        yield path


def _tracked_text_files():
    for path in _repo_files():
        if path.suffix in (".py", ".md", ".json", ".yaml", ".yml", ".sh", ".txt", ".ini"):
            yield path


def test_every_operation_has_input_and_output_models():
    missing = [op for op in OPS if op not in OPERATION_MODELS]
    assert not missing, "no input/output model pair for: " + ", ".join(missing)


def test_input_models_match_the_declared_parameters():
    problems = []
    for op in INFO["operations"]:
        name = op["operation"]
        declared = {p["name"] for p in op.get("parameters", [])}
        model_in, _ = OPERATION_MODELS[name]
        fields = set(model_in.model_fields)
        if declared != fields:
            problems.append("%s: info.json %s vs model %s" % (name, sorted(declared), sorted(fields)))
    assert not problems, "\n".join(problems)


def test_every_operation_has_a_mock_that_validates():
    problems = []
    for op in OPS:
        path = _mock_path(op)
        if not path.exists():
            problems.append(op + ": no mock at " + str(path.relative_to(REPO)))
            continue
        data = json.loads(path.read_text())
        try:
            OPERATION_MODELS[op][1].model_validate(data)
        except Exception as error:
            problems.append("%s: mock does not validate (%s)" % (op, str(error).splitlines()[0][:120]))
    assert not problems, "\n".join(problems)


def test_every_operation_has_an_error_mock():
    problems = []
    for op in OPS:
        path = LIVE / "errors" / (op + ".json")
        if not path.exists():
            problems.append(op + ": no fixtures/live/errors/%s.json" % op)
            continue
        data = json.loads(path.read_text())
        if not isinstance(data.get("error"), str) or not data["error"]:
            problems.append(op + ": error mock has no error text")
        if data.get("source") not in ("live", "synthetic"):
            problems.append(op + ": error mock must say source live or synthetic")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("code", REQUIRED_STATUS)
def test_status_class_error_mocks_exist(code):
    live = LIVE / "status" / (code + ".json")
    synth = SYNTH / "status" / (code + ".json")
    assert live.exists() or synth.exists(), "no status mock for HTTP %s" % code
    if code in SYNTHETIC_STATUS:
        assert synth.exists() and not live.exists(), "HTTP %s is synthetic: keep it in fixtures/synthetic" % code
    else:
        assert live.exists(), "HTTP %s was captured live: the live capture belongs in fixtures/live/status" % code


def test_synthetic_entries_are_explained():
    assert all(reason.strip() for reason in list(SYNTHETIC_OPS.values()) + list(SYNTHETIC_STATUS.values()))
    assert set(SYNTHETIC_OPS) <= set(OPS)


def test_every_operation_is_called_by_an_offline_test():
    text = _test_text()
    untested = [op for op in OPS if not re.search(r"\b%s\b" % re.escape(op), text)]
    assert not untested, "no offline test calls: " + ", ".join(untested)


def test_fixtures_carry_no_real_identifiers():
    bad = []
    for path in list(LIVE.rglob("*.json")) + list(SYNTH.rglob("*.json")):
        text = path.read_text()
        for match in GUID.findall(text):
            if match != ZERO_GUID:
                bad.append("%s: %s" % (path.name, match))
        for match in re.findall(r"[a-z0-9-]+\.(?:onmicrosoft\.com|sharepoint\.com|opinsights\.azure\.com)", text):
            bad.append("%s: %s" % (path.name, match))
        for ip in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
            if not re.match(r"^(203\.0\.113\.|198\.51\.100\.|127\.0\.0\.1$|0\.0\.0\.0$)", ip):
                bad.append("%s: address %s" % (path.name, ip))
    assert not bad, "identifier not sanitised: " + ", ".join(bad)


def test_tracked_files_carry_no_lab_addresses_or_capture_dates():
    """Lab addresses (outside the documentation ranges) and capture dates never go into tracked files."""
    doc_ranges = re.compile(r"^(203\.0\.113\.|198\.51\.100\.|127\.0\.0\.1$|0\.0\.0\.0$)")
    bad = []
    for path in _tracked_text_files():
        text = path.read_text()
        for ip in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
            if not doc_ranges.match(ip):
                bad.append("%s: %s" % (path.name, ip))
        for date in re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", text):
            if date not in ALLOWED_DATES:
                bad.append("%s: capture date %s" % (path.name, date))
    assert not bad, "provenance in tracked files: " + ", ".join(bad)


def test_connector_sources_have_no_en_or_em_dashes():
    bad = []
    for path in _tracked_text_files():
        text = path.read_text(encoding="utf-8")
        if "\u2013" in text or "\u2014" in text:
            bad.append(path.relative_to(REPO).as_posix())
    assert not bad, "en or em dashes in: " + ", ".join(bad)


def test_release_notes_cover_the_declared_version():
    notes = (REPO / "release_notes.md").read_text()
    assert ("## %s" % INFO["version"]) in notes, "release_notes.md has no section for %s" % INFO["version"]
