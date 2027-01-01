"""Publication must not replace a dossier if a generated ID collides."""

from backend.services.research.replay_ledger import ReplayLedger


def test_publish_retries_without_overwriting_existing_id(tmp_path, monkeypatch):
    ledger = ReplayLedger(str(tmp_path))
    taken = "R-2026-FIRST"
    fresh = "R-2026-SECOND"
    old = tmp_path / (taken + ".json")
    old.write_bytes(b"pre-existing dossier")
    ids = iter([taken, fresh])
    monkeypatch.setattr(ledger, "_generate_dossier_id", lambda target: next(ids))
    actual = ledger.record_investigation(
        "claim", "general", "summary", [], [], [], {}, {}
    )
    assert actual == fresh
    assert old.read_bytes() == b"pre-existing dossier"
    assert ReplayLedger(str(tmp_path)).get_dossier(fresh)["session_id"] == fresh
    assert not list(tmp_path.glob(".dossier-*.tmp"))
