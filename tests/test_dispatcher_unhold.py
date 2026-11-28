"""Un-hold decision in ops/dispatcher (#124). Pure function, no network."""
import importlib.util
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

BOT = "brain-bot"
FAILED = [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]
HOLD_AT = datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def d():
    os.environ.setdefault("REPO", "example/repo")
    path = Path(__file__).resolve().parent.parent / "ops" / "dispatcher" / "dispatcher.py"
    spec = importlib.util.spec_from_file_location("dispatcher_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def held_pr(**over):
    pr = {
        "labels": [{"name": "hold"}, {"name": "attempt-2"}, {"name": "needs-human"}],
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "statusCheckRollup": [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        "commits": [{"committedDate": "2026-11-28T13:00:00Z"}, {"committedDate": "2026-11-28T15:00:00Z"}],
        "latestReviews": [],
        "reviewDecision": "",
    }
    pr.update(over)
    return pr


def test_rebased_green_pr_is_unheld(d):
    assert d.should_unhold(held_pr(), HOLD_AT, BOT, BOT)[0] is True


@pytest.mark.parametrize("over, hold_actor, reason", [
    ({"labels": [{"name": "attempt-1"}]}, BOT, "not held"),
    ({"isDraft": True}, BOT, "draft"),
    ({}, "some-human", "human"),
    ({"labels": [{"name": "hold"}, {"name": "needs-human"}, {"name": "nh:phone"}]}, BOT, "open human question"),
    ({"mergeable": "CONFLICTING"}, BOT, "mergeable"),
    ({"mergeable": "UNKNOWN"}, BOT, "mergeable"),
    ({"statusCheckRollup": []}, BOT, "checks"),
    ({"statusCheckRollup": [{"__typename": "CheckRun", "status": "IN_PROGRESS"}]}, BOT, "checks"),
    ({"statusCheckRollup": FAILED}, BOT, "checks"),
    ({"reviewDecision": "CHANGES_REQUESTED"}, BOT, "changes requested"),
    ({"latestReviews": [{"state": "CHANGES_REQUESTED"}]}, BOT, "changes requested"),
    ({"commits": [{"committedDate": "2026-11-28T13:59:59Z"}]}, BOT, "no new commit"),
    ({"commits": []}, BOT, "no new commit"),
])
def test_stays_held(d, over, hold_actor, reason):
    ok, why = d.should_unhold(held_pr(**over), HOLD_AT, hold_actor, BOT)
    assert ok is False
    assert reason in why


def test_unknown_hold_event_stays_held(d):
    assert d.should_unhold(held_pr(), None, None, BOT)[0] is False


def test_nh_review_does_not_block(d):
    pr = held_pr(labels=[{"name": "hold"}, {"name": "needs-human"}, {"name": "nh:review"}])
    assert d.should_unhold(pr, HOLD_AT, BOT, BOT)[0] is True
