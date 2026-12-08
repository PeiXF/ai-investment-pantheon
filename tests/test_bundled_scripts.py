"""The standalone scripts Buffett's skill ships to users: batch screening and update-date checks."""

import csv
import json
import subprocess
import sys

import pytest

from pantheon.skills import DEFAULT_ROOT, SOURCES

SCRIPTS = DEFAULT_ROOT / SOURCES["buffett-investing"] / "scripts"
HEADER = "ticker,company,scope,data_as_of,fiscal_year_end,source,fcf_y1,fcf_y2,fcf_y3,roic_pct,net_debt,ebitda,pe\n"
SOURCE = "https://www.sec.gov/x"


def run(script, *args, stdin=None):
    # The skill tells users to run these with a bare python3, so they get no project path and no site packages.
    return subprocess.run([sys.executable, "-I", "-S", str(SCRIPTS / script), *map(str, args)], input=stdin,
                          capture_output=True, encoding="utf-8", timeout=20)


def company(ticker, *, scope="us_non_financial", fiscal="2025-12-31", fcf=("10", "8", "6"), roic="20",
            net_debt="30", ebitda="30", name=None, pe=""):
    return ",".join((ticker, name or f"{ticker} Inc", scope, "2026-02-20", fiscal, SOURCE, *fcf, roic, net_debt,
                     ebitda, pe)) + "\n"


def test_batch_screen_ranks_passes_and_explains_every_other_row(tmp_path):
    data = tmp_path / "financials.csv"
    data.write_text(HEADER + "".join((
        company("AAA", pe="15"),
        company("BBB", fcf=("10", "-1", "6"), roic="15", net_debt="5", ebitda="10"),
        company("CCC", roic="5"),
        company("DDD", ebitda="-2"),
        company("EEE", scope="specialized"),
        company("FFF", roic=""),
        company("GGG"), company("GGG", roic="30"),
        company("OLD", fiscal="2024-06-30"),
        company("INJ", name="=HYPERLINK(1)", roic="12"),
    )), encoding="utf-8")
    tickers = tmp_path / "tickers.txt"
    tickers.write_text("ticker\nAAA, BBB CCC\nDDD\nEEE\nFFF\nGGG\nOLD\nINJ\nHHH\nAAA\n", encoding="utf-8")
    results = tmp_path / "screening.csv"

    done = run("screen_universe.py", data, "--tickers", tickers, "--as-of", "2026-03-01", "--limit", "2",
               "--results", results)
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout)
    assert summary["counts"] == {"值得初筛": 3, "暂缓": 3, "资料不足": 4}
    assert [row["ticker"] for row in summary["quick_screen"]] == ["AAA", "INJ"] and summary["reserve_count"] == 1

    with results.open(encoding="utf-8-sig", newline="") as handle:
        rows = {row["ticker"]: row for row in csv.DictReader(handle)}
    assert list(rows) == ["AAA", "INJ", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "OLD", "HHH"]
    # Three positive years first, then two; the quick-screen budget leaves the rest in reserve.
    assert [(rows[key]["rank"], rows[key]["next_step"]) for key in ("AAA", "INJ", "BBB")] == [
        ("1", "单家公司快速初筛"), ("2", "单家公司快速初筛"), ("3", "候补")]
    assert rows["AAA"]["net_debt_to_ebitda"] == "1" and rows["AAA"]["pe"] == "15"
    assert rows["BBB"]["reason"] == "3 年中 2 年 FCF 为正，ROIC 15%，净债务 / EBITDA 0.5"
    assert rows["CCC"]["status"] == "暂缓" and "ROIC 5% 低于门槛" in rows["CCC"]["reason"]
    assert rows["DDD"]["status"] == "暂缓" and "EBITDA 非正" in rows["DDD"]["reason"]
    assert rows["EEE"]["status"] == "暂缓" and "行业口径" in rows["EEE"]["reason"]
    assert rows["FFF"]["reason"] == "缺少 roic_pct"
    assert "冲突记录" in rows["GGG"]["reason"] and "超过 550 天" in rows["OLD"]["reason"]
    assert rows["HHH"]["reason"] == "没有匹配的财务记录"
    # A cell that a spreadsheet would run as a formula is written as text.
    assert rows["INJ"]["company"] == "'=HYPERLINK(1)"


@pytest.mark.parametrize("contents, args, message", [
    (HEADER + company("AAA"), ("--results", "{data}"), "results must be a different file"),
    (HEADER + company("AAA"), ("--limit", "-1", "--results", "{out}"), "must be nonnegative"),
    ("company\nAcme\n", ("--results", "{out}"), "包含 ticker 列"),
    (HEADER + company("A A"), ("--results", "{out}"), "无效证券代码"),
])
def test_batch_screen_refuses_inputs_it_cannot_read(tmp_path, contents, args, message):
    data, out = tmp_path / "financials.csv", tmp_path / "out.csv"
    data.write_text(contents, encoding="utf-8")
    done = run("screen_universe.py", data, "--as-of", "2026-03-01",
               *(arg.format(data=data, out=out) for arg in args))
    assert done.returncode != 0 and message in done.stderr and not out.exists()


def test_update_dates_sort_evidence_against_both_cutoffs():
    evidence = [{"id": name, "published_at": day} for name, day in (
        ("old", "2026-01-31"), ("same", "2026-02-01"), ("new", "2026-02-15"), ("edge", "2026-03-01"),
        ("late", "2026-03-02"))] + [{"id": "undated"}]
    done = run("check_update_dates.py", stdin=json.dumps(
        {"baseline_as_of": "2026-02-01", "as_of": "2026-03-01", "evidence": evidence}))
    assert done.returncode == 0, done.stderr
    result = {key: [row["id"] for row in rows] for key, rows in json.loads(done.stdout).items()}
    assert result == {"candidates": ["new", "edge"], "background": ["old"], "same_day_review": ["same"],
                      "after_cutoff": ["late"], "undated": ["undated"]}


@pytest.mark.parametrize("data, message", [
    ({"baseline_as_of": "2026-03-01", "as_of": "2026-02-01", "evidence": []}, "on or after baseline_as_of"),
    ({"baseline_as_of": "2026-2-1", "as_of": "2026-03-01", "evidence": []}, "'2026-2-1'"),
    ({"baseline_as_of": "2026-02-01", "as_of": "2026-03-01", "evidence": {}}, "evidence must be an array"),
    ({"baseline_as_of": "2026-02-01", "as_of": "2026-03-01", "evidence": [{"published_at": 20260215}]},
     "published_at must use YYYY-MM-DD"),
])
def test_update_dates_reject_what_they_cannot_compare(data, message):
    done = run("check_update_dates.py", stdin=json.dumps(data))
    assert done.returncode == 1 and done.stdout == "" and message in done.stderr
