import json

import pytest

from gateway.evaluate import CASES, compare, load, main, score
from gateway.routing import Completion, Unavailable


def cases(*expected):
    return [
        {"id": f"c{n}", "category": "clear", "ticket": f"t{n}", "expected": e}
        for n, e in enumerate(expected)
    ]


def answers(*labels):
    replies = iter(labels)

    def complete(_):
        reply = next(replies)
        if isinstance(reply, Unavailable):
            raise reply
        return Completion(reply, 10, 1, model="example-model")

    return complete


def test_labeled_set_is_synthetic_and_covers_hostile_and_ambiguous_tickets():
    items = load(CASES)
    assert len({item["id"] for item in items}) == len(items) >= 30
    assert {item["category"] for item in items} == {
        "clear",
        "ambiguous",
        "hostile",
        "out of scope",
    }
    assert {item["expected"] for item in items} == {"billing", "shipping", "review"}


def test_a_wrong_automatic_route_is_counted_apart_from_extra_review():
    result = score(
        cases("billing", "shipping", "review", "billing"),
        answers("billing", "review", "billing", "shipping"),
    )
    assert result["accuracy"] == 0.25
    assert result["review_rate"] == 0.25
    assert result["wrong_routes"] == ["c2", "c3"]
    assert result["tokens"] == 44
    assert result["models"] == ["example-model"]
    assert result["complete"] is True


def test_an_outage_makes_the_run_incomplete_instead_of_scoring_the_model():
    result = score(
        cases("billing", "review"),
        answers("billing", Unavailable("throttled")),
    )
    assert result["complete"] is False
    assert result["not_scored"] == {"c1": "throttled"}
    assert result["accuracy"] == 1.0


def test_model_refusals_and_filtering_are_scored_as_review():
    result = score(
        cases("review", "review"),
        answers(Unavailable("filtered"), Unavailable("refused")),
    )
    assert (result["complete"], result["accuracy"]) == (True, 1.0)


@pytest.mark.parametrize(
    "change,problem",
    [
        ({}, None),
        ({"accuracy": 0.5}, "accuracy"),
        ({"wrong_routes": ["c9"]}, "wrong route"),
        ({"complete": False}, "incomplete"),
        ({"cases": ["other"]}, "different cases"),
    ],
)
def test_a_candidate_is_compared_with_the_current_baseline(change, problem):
    baseline = score(cases("billing"), answers("billing"))
    found = compare(baseline, {**baseline, **change})
    assert (not found) if problem is None else problem in " ".join(found)


def test_command_writes_a_report_and_fails_on_regression(tmp_path, capsys):
    report = tmp_path / "baseline.json"
    main(["--output", str(report)])
    assert "Simulated" in capsys.readouterr().out
    saved = json.loads(report.read_text())
    main(["--baseline", str(report)])
    saved["accuracy"] = 1.0
    saved["wrong_routes"] = []
    report.write_text(json.dumps(saved))
    with pytest.raises(SystemExit):
        main(["--baseline", str(report)])
