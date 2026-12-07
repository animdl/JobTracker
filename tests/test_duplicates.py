import pytest

from jobtracker.core.duplicates import (
    find_duplicates,
    normalize_company,
    normalize_url,
)
from jobtracker.core.models import Record


def rec(url="", company="", req_id="", **kw):
    return Record(posting_url=url, company=company, req_id=req_id, applied_on="2026-01-02", **kw)


# --- URL normalization ------------------------------------------------------

@pytest.mark.parametrize(
    "a, b",
    [
        ("HTTPS://Jobs.Example.COM/a/b", "https://jobs.example.com/a/b"),
        ("https://example.com/a/b/", "https://example.com/a/b"),
        ("https://example.com/", "https://example.com"),
        ("https://example.com/a?utm_source=x&utm_medium=y", "https://example.com/a"),
        ("https://example.com/a?UTM_Campaign=x", "https://example.com/a"),
        ("https://example.com/a?gh_src=abc", "https://example.com/a"),
        ("https://example.com/a?source=linkedin", "https://example.com/a"),
        ("https://example.com/a?ref=home", "https://example.com/a"),
        (
            "https://Example.com/a/?id=7&utm_source=x&gh_src=1&ref=r&source=s",
            "https://example.com/a?id=7",
        ),
        ("https://example.com/a?utm_x=1&id=7#top", "https://example.com/a?id=7#top"),
    ],
)
def test_normalized_urls_match(a, b):
    assert normalize_url(a) == normalize_url(b)


@pytest.mark.parametrize(
    "a, b",
    [
        ("https://example.com/jobs?id=1", "https://example.com/jobs?id=2"),
        ("https://example.com/jobs?gh_jid=1", "https://example.com/jobs"),
        ("https://example.com/Jobs/1", "https://example.com/jobs/1"),  # path case kept
        ("https://example.com/a#x", "https://example.com/a#y"),
        ("https://example.com:8443/a", "https://example.com/a"),
        ("https://example.com/a", "https://other.com/a"),
        ("https://example.com/a?referrer=x", "https://example.com/a"),  # not "ref"
    ],
)
def test_meaningful_differences_kept(a, b):
    assert normalize_url(a) != normalize_url(b)


def test_url_normalization_keeps_param_order_and_encoding():
    assert (
        normalize_url("https://EX.com/p?b=2&utm_a=1&a=%20x")
        == "https://ex.com/p?b=2&a=%20x"
    )


def test_url_normalization_does_not_change_record():
    r = rec(url="HTTPS://Example.com/a/?utm_source=x")
    find_duplicates(r, [rec(url="https://example.com/a")])
    assert r.posting_url == "HTTPS://Example.com/a/?utm_source=x"


def test_blank_url():
    assert normalize_url("") == ""


# --- Company normalization --------------------------------------------------

def test_company_normalization():
    assert normalize_company("  Acme   Corp\t ") == normalize_company("acme corp")
    assert normalize_company("STRASSE") == normalize_company("straße")


# --- find_duplicates --------------------------------------------------------

def test_url_match_reports_position():
    rows = [rec(url="https://a.com/1"), rec(url="https://example.com/job/")]
    matches = find_duplicates(rec(url="https://EXAMPLE.com/job?utm_source=li"), rows)
    assert [(m.position, m.by_url, m.by_company_req) for m in matches] == [(1, True, False)]
    assert matches[0].record is rows[1]


def test_company_req_match():
    rows = [rec(url="https://a.com/1", company="  ACME  Corp ", req_id="0042")]
    matches = find_duplicates(rec(url="https://b.com/2", company="acme corp", req_id="0042"), rows)
    assert [(m.position, m.by_url, m.by_company_req) for m in matches] == [(0, False, True)]


def test_req_ids_compared_exactly():
    rows = [rec(url="https://a.com/1", company="Acme", req_id="42")]
    assert find_duplicates(rec(url="https://b.com/2", company="Acme", req_id="0042"), rows) == []
    rows = [rec(url="https://a.com/1", company="Acme", req_id="R-1")]
    assert find_duplicates(rec(url="https://b.com/2", company="Acme", req_id="r-1"), rows) == []


@pytest.mark.parametrize("cand_req, row_req", [("", ""), ("", "0042"), ("0042", ""), ("  ", "  ")])
def test_blank_req_ids_never_match_by_company(cand_req, row_req):
    rows = [rec(url="https://a.com/1", company="Acme", req_id=row_req)]
    assert find_duplicates(rec(url="https://b.com/2", company="Acme", req_id=cand_req), rows) == []


def test_blank_company_never_matches_by_req():
    rows = [rec(url="https://a.com/1", company="", req_id="0042")]
    assert find_duplicates(rec(url="https://b.com/2", company=" ", req_id="0042"), rows) == []


def test_blank_urls_do_not_match_each_other():
    assert find_duplicates(rec(url=""), [rec(url="")]) == []


def test_different_company_same_req_no_match():
    rows = [rec(url="https://a.com/1", company="Acme", req_id="0042")]
    assert find_duplicates(rec(url="https://b.com/2", company="Globex", req_id="0042"), rows) == []


def test_multiple_matches_in_csv_order():
    rows = [
        rec(url="https://example.com/job", company="Other", req_id="1"),  # url
        rec(url="https://unrelated.com/x", company="Zed", req_id="9"),  # none
        rec(url="https://x.com/y", company="ACME", req_id="0042"),  # company+req
        rec(url="https://example.com/job/?ref=a", company="acme", req_id="0042"),  # both
    ]
    cand = rec(url="https://example.com/job", company="Acme", req_id="0042")
    matches = find_duplicates(cand, rows)
    assert [(m.position, m.by_url, m.by_company_req) for m in matches] == [
        (0, True, False),
        (2, False, True),
        (3, True, True),
    ]


def test_exclude_edited_row():
    rows = [
        rec(url="https://example.com/job", company="Acme", req_id="1"),
        rec(url="https://example.com/job/", company="Acme", req_id="2"),
    ]
    # Editing row 0: its own stored values must not count as a duplicate.
    matches = find_duplicates(rows[0], rows, exclude_position=0)
    assert [m.position for m in matches] == [1]
    # Without exclusion, the row matches itself.
    assert [m.position for m in find_duplicates(rows[0], rows)] == [0, 1]


def test_exclude_only_match_gives_none():
    rows = [rec(url="https://example.com/job")]
    assert find_duplicates(rows[0], rows, exclude_position=0) == []
