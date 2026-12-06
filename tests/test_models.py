import datetime as dt

import pytest

from jobtracker.core.models import (
    HEADERS,
    MAX_FIELD_CHARS,
    RESUME_CHOICES,
    STATUS_VALUES,
    Record,
    is_valid_date,
    is_valid_url,
    new_record,
    validate,
)

VALID_URL = "https://jobs.example.com/posting/1"


def test_headers_exact_order():
    assert HEADERS == (
        "req id",
        "company",
        "role",
        "location",
        "applied on",
        "resume",
        "status",
        "posting url",
        "posting text",
        "notes",
    )


def test_choices():
    assert RESUME_CHOICES == ("", "Cyber", "SE")
    assert STATUS_VALUES == ("applied", "in progress", "offer", "rejected")


def test_new_record_defaults():
    rec = new_record(dt.date(2026, 3, 9))
    assert rec.applied_on == "2026-03-09"
    assert rec.status == "applied"
    assert rec.resume == ""
    assert rec.req_id == rec.company == rec.posting_url == rec.notes == ""


def test_new_record_uses_local_today():
    assert new_record().applied_on == dt.date.today().strftime("%Y-%m-%d")


def test_all_fields_are_strings():
    rec = new_record()
    assert all(isinstance(v, str) for v in rec.to_row())


def test_row_round_trip_preserves_values():
    rec = Record(
        req_id="0042",
        company="Zürich Ünïcode AG 🚀",
        role="Engineer",
        location="Remote",
        applied_on="2026-01-02",
        resume="SE",
        status="offer",
        posting_url=VALID_URL,
        posting_text="Line one\nLine two\r\n\n- bullet",
        notes="multi\nline",
    )
    row = rec.to_row()
    assert row[0] == "0042"
    assert Record.from_row(row) == rec
    assert Record.from_dict(rec.to_dict()) == rec
    assert list(rec.to_dict()) == list(HEADERS)


def test_from_row_wrong_length():
    with pytest.raises(ValueError):
        Record.from_row(["a"])


def test_from_dict_unknown_column():
    with pytest.raises(ValueError):
        Record.from_dict({"bogus": "x"})


def test_partial_record_is_valid():
    rec = Record(posting_url=VALID_URL, applied_on="2026-01-02")
    assert validate(rec) == {}


def test_missing_required_fields():
    errors = validate(Record())
    assert set(errors) == {"posting_url", "applied_on"}


@pytest.mark.parametrize(
    "value",
    ["2026-01-02", "2024-02-29", "2000-02-29", "1999-12-31"],
)
def test_valid_dates(value):
    assert is_valid_date(value)


@pytest.mark.parametrize(
    "value",
    [
        "2023-02-29",  # not a leap year
        "1900-02-29",  # century, not a leap year
        "2026-13-01",
        "2026-04-31",
        "2026-1-2",
        "26-01-02",
        "20260102",
        "2026/01/02",
        "2026-01-02T00:00",
        " 2026-01-02",
        "2026-01-02 ",
        "2026-01-02\n",
        "２０２６-01-02",  # full-width digits
        "",
    ],
)
def test_invalid_dates(value):
    assert not is_valid_date(value)
    assert "applied_on" in validate(Record(posting_url=VALID_URL, applied_on=value))


def test_future_date_allowed():
    future = (dt.date.today() + dt.timedelta(days=400)).strftime("%Y-%m-%d")
    assert validate(Record(posting_url=VALID_URL, applied_on=future)) == {}


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://example.com/",
        "HTTPS://Example.COM/Jobs?id=1#frag",
        "https://boards.greenhouse.io/acme/jobs/123?gh_src=abc",
        "https://example.com:8443/x",
        "https://user@example.com/x",
        "http://127.0.0.1/x",
        "http://[::1]/x",
    ],
)
def test_valid_urls(url):
    assert is_valid_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.com/jobs",
        "ftp://example.com/file",
        "mailto:jobs@example.com",
        "javascript:alert(1)",
        "https://",
        "https:///path",
        "http://:80/",
        "https://example.com:notaport/",
        "https://exa mple.com/",
        " https://example.com",
        "https://[::1/",
    ],
)
def test_invalid_urls(url):
    assert not is_valid_url(url)
    assert "posting_url" in validate(Record(posting_url=url, applied_on="2026-01-02"))


@pytest.mark.parametrize("resume", RESUME_CHOICES)
def test_allowed_resume(resume):
    assert validate(Record(posting_url=VALID_URL, applied_on="2026-01-02", resume=resume)) == {}


@pytest.mark.parametrize("resume", ["cyber", "se", "Other", " SE"])
def test_disallowed_resume(resume):
    errors = validate(Record(posting_url=VALID_URL, applied_on="2026-01-02", resume=resume))
    assert set(errors) == {"resume"}


@pytest.mark.parametrize("status", STATUS_VALUES)
def test_allowed_status(status):
    assert validate(Record(posting_url=VALID_URL, applied_on="2026-01-02", status=status)) == {}


@pytest.mark.parametrize("status", ["", "Applied", "interviewing", "in-progress"])
def test_disallowed_status(status):
    errors = validate(Record(posting_url=VALID_URL, applied_on="2026-01-02", status=status))
    assert set(errors) == {"status"}


def test_core_modules_are_tk_free():
    import jobtracker.core.duplicates
    import jobtracker.core.models

    for mod in (jobtracker.core.models, jobtracker.core.duplicates):
        with open(mod.__file__, encoding="utf-8") as fh:
            assert "tkinter" not in fh.read()


@pytest.mark.parametrize("attr", ["posting_text", "notes", "company"])
def test_field_length_limit(attr):
    ok = Record(posting_url=VALID_URL, applied_on="2026-01-02", **{attr: "x" * MAX_FIELD_CHARS})
    assert validate(ok) == {}
    too_long = ok.copy(**{attr: "x" * (MAX_FIELD_CHARS + 1)})
    assert set(validate(too_long)) == {attr}
