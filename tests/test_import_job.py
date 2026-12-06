import threading

import httpx

from jobtracker.core.importer import (
    ImportJob,
    ImportResult,
    ImportStatus,
    apply_import,
    apply_paste,
    fetch_posting,
)
from jobtracker.core.models import Record

URL = "https://jobs.example.com/posting/1"


def _form(**changes: str) -> Record:
    base = Record(
        posting_url=URL,
        company="Typed Co",
        role="Typed role",
        location="Typed place",
        req_id="T-1",
        applied_on="2026-12-06",
        resume="SE",
        status="in progress",
        posting_text="typed text",
        notes="my notes",
    )
    return base.copy(**changes)


def _wait(job: ImportJob) -> ImportResult:
    job.join(5)
    result = job.poll()
    assert result is not None
    return result


# --- ImportJob -----------------------------------------------------------------

def test_job_runs_fetch_off_the_calling_thread_and_delivers_once():
    seen = {}

    def fetch(url):
        seen["url"] = url
        seen["thread"] = threading.current_thread()
        return ImportResult(ImportStatus.OK, company="Acme", posting_text="Do things")

    job = ImportJob(URL, fetch).start()
    result = _wait(job)
    assert result.company == "Acme"
    assert seen["url"] == URL
    assert seen["thread"] is not threading.current_thread()
    assert seen["thread"].daemon
    assert not job.running
    assert job.poll() is None  # delivered only once


def test_job_poll_is_none_while_running():
    release = threading.Event()

    def fetch(url):
        release.wait(5)
        return ImportResult(ImportStatus.OK, posting_text="x")

    job = ImportJob(URL, fetch).start()
    assert job.poll() is None
    assert job.running
    release.set()
    assert _wait(job).ok


def test_canceled_job_drops_its_result_and_leaves_other_jobs_alone():
    release = threading.Event()

    def slow(url):
        release.wait(5)
        return ImportResult(ImportStatus.OK, company=url, posting_text="x")

    closed = ImportJob("https://a.example.com/1", slow).start()
    other = ImportJob("https://b.example.com/2", slow).start()
    closed.cancel()
    assert not closed.running
    release.set()
    closed.join(5)
    assert closed.poll() is None
    assert _wait(other).company == "https://b.example.com/2"


def test_job_turns_an_unexpected_exception_into_a_paste_fallback():
    def broken(url):
        raise RuntimeError("boom")

    result = _wait(ImportJob(URL, broken).start())
    assert result.status is ImportStatus.NETWORK_ERROR
    assert result.needs_paste
    assert "boom" in result.message


def test_job_with_real_fetch_reports_blocked_posting_for_paste():
    transport = httpx.MockTransport(lambda request: httpx.Response(403, text="nope"))
    job = ImportJob(URL, lambda url: fetch_posting(url, transport=transport)).start()
    result = _wait(job)
    assert result.status is ImportStatus.HTTP_ERROR
    assert result.needs_paste


# --- Applying results ---------------------------------------------------------------

def test_apply_import_replaces_imported_fields_and_keeps_the_rest():
    result = ImportResult(
        ImportStatus.OK,
        company="Acme",
        role="Engineer",
        location="Remote",
        req_id="0042",
        posting_text="Build things.",
    )
    record = apply_import(_form(), result)
    assert (record.company, record.role, record.location, record.req_id) == (
        "Acme", "Engineer", "Remote", "0042",
    )
    assert record.posting_text == "Build things."
    assert record.posting_url == URL
    assert (record.applied_on, record.resume, record.status, record.notes) == (
        "2026-12-06", "SE", "in progress", "my notes",
    )


def test_apply_import_leaves_uncertain_fields_blank():
    result = ImportResult(ImportStatus.OK, role="Engineer", posting_text="Text")
    record = apply_import(_form(), result)
    assert record.company == ""
    assert record.location == ""
    assert record.req_id == ""
    assert record.role == "Engineer"


def test_apply_paste_cleans_text_and_keeps_url():
    pasted = (
        "About the role:\n"
        "You will build tools.\n"
        "\n"
        "Responsibilities:\n"
        "* Write code\n"
        "* Review code\n"
        "\n"
        "Benefits:\n"
        "Free snacks\n"
    )
    result = ImportResult(ImportStatus.HTTP_ERROR, message="blocked", http_status=403)
    record = apply_paste(_form(), result, pasted)
    assert record.posting_url == URL
    assert "You will build tools." in record.posting_text
    assert "- Write code" in record.posting_text
    assert "Free snacks" not in record.posting_text
    # A blocked page identified nothing: those fields are blank for review.
    assert (record.company, record.role, record.location, record.req_id) == ("", "", "", "")
    assert record.notes == "my notes"


def test_apply_paste_keeps_structured_fields_from_a_page_without_description():
    result = ImportResult(
        ImportStatus.NO_DESCRIPTION, company="Acme", role="Engineer", message="none"
    )
    record = apply_paste(_form(), result, "Do the job well.")
    assert record.company == "Acme"
    assert record.role == "Engineer"
    assert record.location == ""
    assert record.posting_text == "Do the job well."
