"""Offline tests for the chargeback report. Nothing here calls Azure."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

import pytest

from token_ledger import cli
from token_ledger.chargeback import (
    ChargebackError,
    Month,
    Usage,
    build_query,
    build_report,
    chargeback,
    fetch_usage,
    parse_rows,
    price_model_name,
    render,
    write_csvs,
)
from token_ledger.prices import PriceTableError, default_table_path, load, repository_file

TODAY = date(2027, 2, 10)
JANUARY = Month.parse("2027-01")
WORKSPACE = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(scope="module")
def table():
    return load(default_table_path())


def _usage(**overrides) -> Usage:
    values = {
        "team": "team-alpha",
        "app": "chatbot",
        "model": "gpt-5.4-mini",
        "deployment": "gpt-5.4-mini",
        "calls": 10,
        "calls_without_tokens": 0,
        "prompt_tokens": 1_000_000,
        "completion_tokens": 100_000,
    } | overrides
    values.setdefault("total_tokens", values["prompt_tokens"] + values["completion_tokens"])
    return Usage(**values)


def _report(table, *usage, **options):
    return build_report(usage, **({"month": JANUARY, "table": table, "today": TODAY} | options))


def _read(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# --- month and query ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("2027-01", date(2027, 1, 1), date(2027, 2, 1)),
        ("2026-12", date(2026, 12, 1), date(2027, 1, 1)),
    ],
)
def test_month_covers_exactly_one_calendar_month(text, start, end):
    assert Month.parse(text) == Month(start, end)


@pytest.mark.parametrize("text", ["2027-13", "2027-00", "2027-1", "27-01", "2027-01-01", "", "x"])
def test_month_rejects_anything_else(text):
    with pytest.raises(ChargebackError, match="--month"):
        Month.parse(text)


def test_query_is_the_committed_file_verbatim():
    first, rest = build_query(JANUARY).split("\n", 1)
    assert first == "let _from = datetime(2027-01-01); let _to = datetime(2027-02-01);"
    assert rest == repository_file("queries/chargeback-monthly.kql").read_text()


# --- costing ------------------------------------------------------------------


def test_cost_matches_a_hand_calculation(table):
    """1M input at $0.75/M plus 100K output at $4.50/M."""
    assert _report(table, _usage()).total == Decimal("1.20")


def test_models_priced_per_1k_and_per_1m_add_up(table):
    """gpt-4.1 is priced per 1K tokens: $2.00 for 1M input plus $0.80 for 100K output."""
    report = _report(table, _usage(), _usage(model="gpt-4.1"))
    assert report.total == Decimal("4.00")


def test_small_rows_are_not_rounded_away(table):
    """Each row costs $0.00000075; rounding per row would bill nothing."""
    rows = [_usage(app=f"app-{n}", prompt_tokens=1, completion_tokens=0) for n in range(1000)]
    assert _report(table, *rows).total == Decimal("0.00075")


@pytest.mark.parametrize(
    ("logged", "priced"),
    [
        ("gpt-5.4-mini-2026-03-17", "gpt-5.4-mini"),
        ("gpt-5.4-mini", "gpt-5.4-mini"),
        ("gpt-4.1", "gpt-4.1"),
    ],
)
def test_version_date_is_dropped_from_the_model_name(logged, priced):
    assert price_model_name(logged) == priced


@pytest.mark.parametrize("model", ["made-up-model", "unknown", "gpt-5.4-mini-preview"])
def test_unpriced_model_stops_the_report(table, model):
    with pytest.raises(PriceTableError, match="no price"):
        _report(table, _usage(), _usage(model=model))


def test_unpriced_deployment_type_stops_the_report(table):
    with pytest.raises(PriceTableError, match="no price"):
        _report(table, _usage(), deployment_type="Standard")


def test_calls_without_tokens_cost_nothing_but_are_reported(table):
    lost = _usage(model="unknown", calls_without_tokens=10, prompt_tokens=0, completion_tokens=0)
    report = _report(table, _usage(), lost)
    assert report.total == Decimal("1.20")
    assert "10 calls logged no token counts" in render(report)


# --- warnings -----------------------------------------------------------------


def test_a_clean_month_has_no_warnings(table):
    assert _report(table, _usage()).warnings == ()


def test_warns_when_prices_are_stale(table):
    fetched = table.source.fetched_on
    fresh = _report(table, _usage(), today=date.fromordinal(fetched.toordinal() + 90))
    stale = _report(table, _usage(), today=date.fromordinal(fetched.toordinal() + 91))
    assert not any("days old" in w for w in fresh.warnings)
    assert any("91 days old" in w for w in stale.warnings)


def test_warns_when_the_price_is_newer_than_the_month(table):
    report = _report(table, _usage(), month=Month.parse("2026-02"))
    assert sum("took effect on 2026-03-01" in w for w in report.warnings) == 2


def test_warns_when_the_month_is_not_over(table):
    report = _report(table, _usage(), today=date(2027, 1, 31))
    assert any("not over yet" in w for w in report.warnings)
    assert not any(
        "not over" in w for w in _report(table, _usage(), today=date(2027, 2, 1)).warnings
    )


def test_warns_about_cost_without_a_team(table):
    report = _report(table, _usage(team="unattributed"))
    assert any("1.2000 USD could not be matched to a team" in w for w in report.warnings)


def test_warns_when_token_columns_disagree(table):
    report = _report(table, _usage(total_tokens=5))
    assert any("not prompt + completion" in w for w in report.warnings)


def test_summary_states_the_limits(table):
    text = render(_report(table, _usage()))
    assert "upper bound" in text
    assert "not an invoice" in text
    assert "Cost Management" in text


# --- refusals -----------------------------------------------------------------


def test_empty_month_is_an_error_not_a_zero_bill(table):
    with pytest.raises(ChargebackError, match="no usage found"):
        _report(table)


def test_future_month_is_refused(table):
    with pytest.raises(ChargebackError, match="not started"):
        _report(table, _usage(), month=Month.parse("2027-03"))


ROW = {
    "Team": "team-alpha",
    "App": "chatbot",
    "Model": "gpt-5.4-mini",
    "Deployment": "gpt-5.4-mini",
    "Calls": 1,
    "CallsWithoutTokens": 0,
    "PromptTokens": 2,
    "CompletionTokens": 3,
    "TotalTokens": 5,
}


def test_query_output_columns_match_what_the_report_reads():
    """The parser and the KQL file must name the same columns."""
    query = repository_file("queries/chargeback-monthly.kql").read_text()
    final = query.split("end of shared usage block")[1]
    for column in ROW:
        assert column in final


@pytest.mark.parametrize(
    "change", [{"Team": ""}, {"Model": None}, {"PromptTokens": None}, {"Calls": -1}, {"Calls": "1"}]
)
def test_bad_rows_are_refused(change):
    assert parse_rows([ROW])[0].total_tokens == 5
    with pytest.raises(ChargebackError, match="query row 0"):
        parse_rows([ROW | change])


# --- CSV output ---------------------------------------------------------------


def test_writes_a_rollup_and_one_file_per_team(table, tmp_path):
    report = _report(
        table, _usage(), _usage(app="search", prompt_tokens=7), _usage(team="team-beta")
    )
    paths = write_csvs(report, tmp_path / "out")
    assert [p.name for p in paths] == [
        "chargeback-2027-01.csv",
        "chargeback-2027-01-team-alpha.csv",
        "chargeback-2027-01-team-beta.csv",
    ]
    rollup, alpha, beta = (_read(p) for p in paths)
    assert [row["team"] for row in rollup] == ["team-alpha", "team-beta"]
    assert sum(Decimal(row["cost"]) for row in alpha) == Decimal(rollup[0]["cost"])
    assert sum(Decimal(row["cost"]) for row in rollup) == report.total
    assert beta[0]["input_price_per_1m"] == "0.75"
    assert beta[0]["output_price_per_1m"] == "4.5"
    for row in rollup + alpha + beta:
        assert row["price_fetched_at"] == table.source.fetched_at
        assert row["cost_basis"].startswith("upper bound")


def test_caller_supplied_names_cannot_become_formulas(table, tmp_path):
    """x-app-id is free text from the caller, and the CSV is opened in a spreadsheet."""
    report = _report(table, _usage(app="=HYPERLINK(1)"), _usage(app="@x"), _usage(app="normal"))
    detail = _read(write_csvs(report, tmp_path)[1])
    assert [row["app"] for row in detail] == ["'=HYPERLINK(1)", "'@x", "normal"]


def test_team_names_cannot_escape_the_output_folder(table, tmp_path):
    out = tmp_path / "out"
    paths = write_csvs(_report(table, _usage(team="../../evil")), out)
    assert all(path.parent == out for path in paths)
    assert [p.name for p in tmp_path.iterdir()] == ["out"]


def test_teams_that_would_share_a_file_are_refused(table, tmp_path):
    with pytest.raises(ChargebackError, match="same file name"):
        write_csvs(_report(table, _usage(team="a.b"), _usage(team="a b")), tmp_path)


def test_nothing_is_written_when_pricing_fails(table, tmp_path):
    with pytest.raises(PriceTableError):
        chargeback(
            month="2027-01",
            out=tmp_path / "out",
            table=table,
            workspace_id=WORKSPACE,
            fetch=lambda *_: [_usage(model="made-up-model")],
        )
    assert not (tmp_path / "out").exists()


# --- Log Analytics client -----------------------------------------------------


@pytest.fixture
def azure(monkeypatch):
    """Replace the client and credential, keeping the SDK's real result types."""
    query = pytest.importorskip("azure.monitor.query")
    identity = pytest.importorskip("azure.identity")
    calls = []

    class Fake:
        response = None

        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def query_workspace(self, workspace_id, text, *, timespan):
            calls.append((workspace_id, text, timespan))
            if isinstance(Fake.response, Exception):
                raise Fake.response
            return Fake.response

    monkeypatch.setattr(query, "LogsQueryClient", Fake)
    monkeypatch.setattr(identity, "DefaultAzureCredential", Fake)
    Fake.calls = calls
    return Fake


def _logs_table(*rows):
    from azure.monitor.query import LogsTable

    columns = list(ROW)
    return LogsTable(
        name="PrimaryResult",
        columns=columns,
        columns_types=["string"] * 4 + ["long"] * 5,
        rows=[[row[c] for c in columns] for row in rows],
    )


def test_fetch_reads_rows_from_the_sdk_result(azure):
    from azure.monitor.query import LogsQueryResult

    azure.response = LogsQueryResult(tables=[_logs_table(ROW)])
    assert fetch_usage(WORKSPACE, "q") == parse_rows([ROW])
    assert azure.calls == [(WORKSPACE, "q", None)]


def test_partial_result_is_refused(azure):
    """The SDK returns partial data without raising; billing from it would be too low."""
    from azure.monitor.query import LogsQueryPartialResult

    azure.response = LogsQueryPartialResult(
        partial_data=[_logs_table(ROW)], partial_error="result too large"
    )
    with pytest.raises(ChargebackError, match="only part of the result"):
        fetch_usage(WORKSPACE, "q")


def test_login_failure_is_a_clean_error(azure):
    from azure.core.exceptions import ClientAuthenticationError

    azure.response = ClientAuthenticationError("no credential\nlong trace")
    with pytest.raises(ChargebackError, match=r"query failed: no credential$"):
        fetch_usage(WORKSPACE, "q")


# --- CLI ----------------------------------------------------------------------


def test_cli_needs_a_workspace(monkeypatch, capsys):
    monkeypatch.delenv(cli.WORKSPACE_ID_VARIABLE, raising=False)
    assert cli.main(["chargeback", "--month", "2026-12"]) == 2
    assert cli.WORKSPACE_ID_VARIABLE in capsys.readouterr().err


def test_cli_end_to_end(azure, monkeypatch, capsys, tmp_path):
    from azure.monitor.query import LogsQueryResult

    azure.response = LogsQueryResult(tables=[_logs_table(ROW)])
    monkeypatch.setenv(cli.WORKSPACE_ID_VARIABLE, WORKSPACE)
    assert cli.main(["chargeback", "--month", "2026-12", "--out", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "TOTAL" in output
    assert WORKSPACE not in output
    assert (tmp_path / "chargeback-2026-12-team-alpha.csv").is_file()
