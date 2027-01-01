import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.services import research_queue as queue
from backend.services.investigation_history import get_report, record_result
from backend.services.research.article_library import Library, current, event_key


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    from backend.db import database
    monkeypatch.setattr(database, "SQLITE_DB_PATH", str(tmp_path / "history.sqlite"))
    monkeypatch.setenv("AEGIS_HISTORY_STORE", "sqlite")


def add(library, n):
    link = {"url": f"https://news{n}.example/story", "title": "Acme results for Q2",
            "publisher": f"news{n}.example"}
    item = SimpleNamespace(canonical_url=link["url"] + "?token=secret", metadata={},
        content="Recommended Video\nAcme announced results for the second quarter on Wednesday. "
                "Its board also confirmed a change to the dividend policy.\nSubscribe to our newsletter.")
    return library.capture(item, link, "Acme")


def test_library():
    library = Library()
    first = add(library, 1)
    assert add(library, 1) == first
    assert add(library, 2)["duplicate_of"] == first["id"]
    assert len(first["passages"]) == 2 and "secret" not in str(first)
    assert len(library.snapshot()["highlights"]) == 1
    assert event_key("Acme earns $3.2 million Q1", "Acme") != event_key("Acme earns $3.2 million Q2", "Acme")


def test_recovery_and_cancellation(monkeypatch):
    key = uuid4()
    uid = queue.submit("personal", {"name": "Ada"}, key)
    assert queue.submit("personal", {"name": "Ada"}, key) == uid
    with pytest.raises(ValueError):
        queue.submit("personal", {"name": "Different"}, key)
    _, owner, *_ = queue.claim()
    assert not queue.claim()
    assert queue.update(uid, owner, card=add(Library(), 1))
    cursor = queue.read(uid)["cursor"]
    assert len(queue.read(uid)["articles"]) == 1 and not queue.read(uid, cursor)["articles"]
    with queue.transaction() as db:
        db.execute("UPDATE research_jobs SET until_at=0")
    new = queue.claim()
    assert new[0] == uid and new[1] != owner
    assert not queue.update(uid, owner, state="complete")
    assert not queue.cancel(uid, uuid4())
    assert queue.cancel(uid, key)
    assert queue.read(uid)["state"] == "cancelled"
    assert not queue.claim()


def test_complete_roundtrip(monkeypatch):
    from backend.api import research_jobs as api
    from fastapi import Response

    async def callback(request):
        add(current.get(), 1)
        add(current.get(), 2)
        return await record_result({"unified_report": {"_meta": {"query": request.name}, "evidence": {}}})

    monkeypatch.setitem(api.AGENTS, "personal", (api.agents.PersonalScanRequest, callback))
    uid = api.submit(api.Submission(agent="personal", payload={"name": "Ada"}, key=uuid4()))["id"]
    asyncio.run(api.process(queue.claim()))
    response = api.status(uid, Response())
    assert response["state"] == "complete"
    saved = get_report(uid)
    assert response["articles"] == saved["article_library"]["items"] == response["result"]["unified_report"]["article_library"]["items"]
    assert len(response["articles"]) == 2


def test_feed_rotation_uses_directory_and_channel_permissions():
    from backend.services.research.planned_source_reads import complementary_feeds
    seeds = complementary_feeds("Technology developments", "trending", ["technology"], [])
    assert len({x.source_domain for x in seeds}) >= 2
    assert all(x.metadata["discovery_kind"] == "FEED_INDEX" and not x.content for x in seeds)
    assert not complementary_feeds("India", "trending", [], [], ["web"])
    assert not complementary_feeds("site:example.com", "trending", [], [])
