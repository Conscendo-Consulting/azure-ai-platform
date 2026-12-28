import json
from contextlib import nullcontext

import pytest

from gateway.evaluate import (
    CASES,
    add_review_cost,
    compare,
    cost,
    effort,
    load,
    main,
    percentile,
    score,
)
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


@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_baseline_cannot_be_overwritten(tmp_path, alias):
    baseline = tmp_path / "baseline.json"
    main(["--output", str(baseline)])
    saved = json.loads(baseline.read_text())
    saved["accuracy"] = 1.0
    baseline.write_text(json.dumps(saved))
    output = tmp_path / "candidate.json"
    if alias == "same":
        output = baseline
    elif alias == "symlink":
        output.symlink_to(baseline)
    else:
        output.hardlink_to(baseline)
    with pytest.raises(SystemExit):
        main(["--baseline", str(baseline), "--output", str(output)])
    assert json.loads(baseline.read_text()) == saved


@pytest.mark.parametrize(
    "change", [{"ticket": "changed"}, {"category": "other"}, {"expected": "shipping"}]
)
def test_changed_case_under_same_id_is_not_comparable(change):
    items = cases("billing")
    old = score(items, answers("billing"))
    new = score([{**items[0], **change}], answers(change.get("expected", "billing")))
    assert compare(old, new)


def test_switching_wrong_automatic_destinations_is_a_regression():
    items = cases("review")
    assert compare(score(items, answers("billing")), score(items, answers("shipping")))


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        cases("billing") * 2,
        cases("bogus"),
        [{}],
        cases("billing")
        + [{"id": "x", "ticket": " ", "category": "clear", "expected": "review"}],
    ],
)
def test_invalid_cases_fail_before_inference(invalid):
    with pytest.raises(ValueError):
        score(invalid, lambda _: pytest.fail("Called the model"))


def test_reports_are_versioned_and_distinguish_fixtures():
    items = cases("billing")
    live = score(items, answers("billing"), mode="gateway")
    simulated = score(items, answers("billing"), mode="fixture")
    assert compare(live, simulated)
    assert compare({}, live)
    assert live["schema_version"] and live["started_at"]
    assert live["results"]["c0"] == {
        "expected": "billing",
        "actual": "billing",
        "reason": "accepted",
    }
    assert "t0" not in json.dumps(live)


@pytest.mark.parametrize(
    "option,value", [("--min-accuracy", "0.9"), ("--max-wrong-routes", "0")]
)
def test_absolute_limits_apply_even_without_baseline(option, value):
    with pytest.raises(SystemExit) as error:
        main([option, value])
    assert "accuracy" in str(error.value) or "wrong route" in str(error.value)


def test_fixture_baseline_rejected_before_gateway_call(tmp_path, monkeypatch):
    path = tmp_path / "fixture.json"
    main(["--output", str(path)])
    monkeypatch.setattr(
        "gateway.evaluate.AzureCliCredential", lambda: pytest.fail("Started Azure run")
    )
    with pytest.raises(SystemExit):
        main(
            [
                "--baseline",
                str(path),
                "--gateway",
                "https://demo.azure-api.net",
                "--audience",
                "00000000-0000-0000-0000-000000000001",
            ]
        )


def test_gateway_report_records_only_configured_deployment_fields(
    tmp_path, monkeypatch
):
    path = tmp_path / "live.json"
    metadata = {
        "name": "ticket-router",
        "model": "example",
        "version": "1",
        "policy_prompt_sha256": "b" * 64,
    }
    monkeypatch.setattr("gateway.evaluate.httpx.Client", lambda **_: nullcontext())
    monkeypatch.setattr("gateway.evaluate.AzureCliCredential", lambda: None)
    monkeypatch.setattr(
        "gateway.evaluate.classify",
        lambda *_: Completion("review", 8, 1, model="example-1"),
    )
    main(
        [
            "--gateway",
            "https://demo.azure-api.net",
            "--audience",
            "00000000-0000-0000-0000-000000000001",
            "--delay",
            "0",
            "--output",
            str(path),
            "--deployment",
            json.dumps({**metadata, "ignored": "extra"}),
        ]
    )
    saved = json.loads(path.read_text())
    assert saved["deployment"] == metadata
    assert saved["models"] == ["example-1"]
    assert saved["mode"] == "gateway"


def test_cli_rejects_genuine_accuracy_regression(tmp_path):
    path = tmp_path / "baseline.json"
    items = load(CASES)
    baseline = score(items, answers(*(item["expected"] for item in items)))
    path.write_text(json.dumps(baseline))
    candidate = tmp_path / "candidate.json"
    with pytest.raises(SystemExit, match="Lower accuracy"):
        main(["--baseline", str(path), "--output", str(candidate)])
    assert json.loads(path.read_text()) == baseline
    assert json.loads(candidate.read_text())["accuracy"] < 1.0


def test_reject_invalid_limits_and_case_overwrite(tmp_path):
    for option, value in [
        ("--min-accuracy", "nan"),
        ("--min-accuracy", "1.01"),
        ("--max-wrong-routes", "-1"),
    ]:
        with pytest.raises(SystemExit):
            main([option, value])
    path = tmp_path / "input.jsonl"
    original = CASES.read_bytes()
    path.write_bytes(original)
    with pytest.raises(SystemExit):
        main(["--cases", str(path), "--output", str(path)])
    assert path.read_bytes() == original


@pytest.mark.parametrize("bad", ["missing folder", "a folder", "file as folder"])
def test_unwritable_output_fails_before_any_case_runs(tmp_path, monkeypatch, bad):
    (tmp_path / "file").write_text("")
    output = {
        "missing folder": tmp_path / "nope" / "report.json",
        "a folder": tmp_path,
        "file as folder": tmp_path / "file" / "report.json",
    }[bad]
    monkeypatch.setattr(
        "gateway.evaluate.score", lambda *_, **__: pytest.fail("Ran the cases")
    )
    with pytest.raises(SystemExit):
        main(["--output", str(output)])


def test_checking_the_output_leaves_no_file_and_keeps_an_old_report(
    tmp_path, monkeypatch
):
    old = tmp_path / "old.json"
    old.write_text("previous")

    def stop(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr("gateway.evaluate.score", stop)
    for output in (old, tmp_path / "new.json"):
        with pytest.raises(KeyboardInterrupt):
            main(["--output", str(output)])
    assert old.read_text() == "previous"
    assert list(tmp_path.iterdir()) == [old]


def test_results_are_printed_if_the_report_cannot_be_written(
    tmp_path, monkeypatch, capsys
):
    def full(*_, **__):
        raise OSError("No space left on device")

    monkeypatch.setattr("pathlib.Path.write_text", full)
    with pytest.raises(SystemExit, match="Could not write"):
        main(["--output", str(tmp_path / "report.json")])
    assert '"results"' in capsys.readouterr().out


def test_a_failed_run_cannot_become_the_baseline(tmp_path):
    failed = tmp_path / "failed.json"
    with pytest.raises(SystemExit):
        main(["--min-accuracy", "0.99", "--output", str(failed)])
    with pytest.raises(SystemExit) as error:
        main(["--baseline", str(failed)])
    assert error.value.code == 2  # Rejected before any case runs.
    good = score(cases("billing"), answers("billing"))
    assert compare({**good, "problems": ["Too many wrong routes."]}, good)
    assert not compare({**good, "problems": []}, good)


def test_slow_calls_and_cost_per_correct_decision_are_reported(monkeypatch):
    ticks = iter([0.0, 0.1, 1.0, 1.2, 2.0, 5.0])
    monkeypatch.setattr("gateway.evaluate.time.monotonic", lambda: next(ticks))
    result = score(
        cases("billing", "shipping", "billing"),
        answers("billing", "billing", Unavailable("timeout")),
    )
    assert result["latency_ms"] == {"p50": 200.0, "p95": 3000.0, "max": 3000.0}
    priced = cost(result, 2.0, 8.0)
    assert priced["total"] == pytest.approx((20 * 2 + 2 * 8) / 1_000_000)
    assert priced["per_correct_decision"] == priced["total"]
    assert priced["calls_without_usage"] == 1
    assert priced["complete"] is False


def test_percentile_and_cost_without_a_correct_answer():
    assert percentile([5.0], 0.95) == 5.0
    result = score(cases("billing"), answers("shipping"))
    priced = cost(result, 1.0, 1.0)
    assert priced["complete"] is True
    assert priced["per_correct_decision"] is None


def test_one_price_alone_is_refused(capsys):
    with pytest.raises(SystemExit):
        main(["--input-price", "1"])
    assert "Provide both" in capsys.readouterr().err


def test_review_work_can_outweigh_a_lower_token_bill():
    expected = ("billing", "shipping", "review", "billing")

    def compared(tokens_price, *labels):
        result = score(cases(*expected), answers(*labels))
        spend = cost(result, tokens_price, tokens_price)
        work = effort(result, 3, 10)
        add_review_cost(spend, work, 60, result["correct"])
        return spend, work

    careful, careful_work = compared(10, "billing", "shipping", "review", "billing")
    cheap, cheap_work = compared(1, "billing", "review", "review", "shipping")

    assert (careful_work["reviewed"], careful_work["corrected"]) == (1, 0)
    assert careful_work["total_minutes"] == 3
    assert (cheap_work["reviewed"], cheap_work["corrected"]) == (2, 1)
    assert cheap_work["total_minutes"] == 16
    assert cheap["per_correct_decision"] < careful["per_correct_decision"]
    assert (
        cheap["per_correct_decision_with_review"]
        > careful["per_correct_decision_with_review"]
    )


def test_command_reports_effort_and_review_cost(tmp_path):
    output = tmp_path / "report.json"
    main(
        [
            "--output", str(output),
            "--input-price", "1", "--output-price", "2",
            "--review-minutes", "4", "--correction-minutes", "10",
            "--hourly-rate", "30",
        ]
    )  # fmt: skip
    report = json.loads(output.read_text())
    work, spend = report["effort"], report["cost"]
    assert work["total_minutes"] == work["reviewed"] * 4 + work["corrected"] * 10
    assert spend["review_total"] == work["total_minutes"] / 2
    assert spend["total_with_review"] == spend["total"] + spend["review_total"]


@pytest.mark.parametrize(
    "arguments",
    [
        ["--review-minutes", "4"],
        ["--review-minutes", "-1", "--correction-minutes", "1"],
        ["--review-minutes", "nan", "--correction-minutes", "1"],
        ["--hourly-rate", "30"],
        ["--review-minutes", "4", "--correction-minutes", "1", "--hourly-rate", "30"],
    ],
)
def test_incomplete_review_assumptions_are_refused(arguments):
    with pytest.raises(SystemExit):
        main(arguments)


def test_effort_separates_technical_fallback_from_model_review():
    report = score(
        cases("review", "billing", "shipping"),
        answers("review", Unavailable("timeout"), "billing"),
    )
    work = effort(report, 3, 10)
    assert work["model_reviews"] == 1
    assert work["technical_reviews"] == 1
    assert work["reviewed"] == 2
    assert work["corrected"] == 1
    assert work["total_minutes"] == 16
