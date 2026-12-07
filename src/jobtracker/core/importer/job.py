"""Run one posting import in a background thread for one editor form.

Tk-free so the threading and the record updates can be tested without a
window. The editor (:mod:`jobtracker.ui.editor`) owns at most one
:class:`ImportJob` per form and polls it from the Tk thread with ``after``;
the worker thread never touches Tk. When the form closes it calls
:meth:`ImportJob.cancel`, so a result that arrives later is dropped without
affecting any other form.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from jobtracker.core.importer.cleanup import clean_pasted_text
from jobtracker.core.importer.fetch import ImportResult, ImportStatus, fetch_posting
from jobtracker.core.models import Record

Fetcher = Callable[[str], ImportResult]


class ImportJob:
    """One background import of ``url``.

    :meth:`poll` returns the result once (and only once) after the worker
    finishes, or ``None`` while it is running or after :meth:`cancel`.
    """

    def __init__(self, url: str, fetch: Fetcher = fetch_posting) -> None:
        self.url = url
        self._fetch = fetch
        self._lock = threading.Lock()
        self._result: ImportResult | None = None
        self._finished = False
        self._delivered = False
        self._canceled = False
        self._thread = threading.Thread(
            target=self._run, name="posting-import", daemon=True
        )

    def start(self) -> ImportJob:
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            result = self._fetch(self.url)
        except Exception as exc:  # fetch_posting should not raise; be safe
            result = ImportResult(
                ImportStatus.NETWORK_ERROR, message=f"Could not import the posting: {exc}"
            )
        with self._lock:
            self._result = result
            self._finished = True

    @property
    def running(self) -> bool:
        """True until the result is delivered or the job is canceled."""
        with self._lock:
            return not (self._delivered or self._canceled)

    def poll(self) -> ImportResult | None:
        with self._lock:
            if self._canceled or self._delivered or not self._finished:
                return None
            self._delivered = True
            return self._result

    def cancel(self) -> None:
        """Drop the result (the form closed). The worker finishes on its own
        (bounded by the importer's timeout); its result is discarded."""
        with self._lock:
            self._canceled = True

    def join(self, timeout: float | None = None) -> None:
        """For tests."""
        self._thread.join(timeout)


def apply_import(record: Record, result: ImportResult) -> Record:
    """``record`` with the imported fields replaced by ``result``'s values
    (blank where the import was unsure). The posting URL and every other
    field are kept."""
    return result.apply_to(record)


def apply_paste(record: Record, result: ImportResult, pasted: str) -> Record:
    """``record`` after the paste fallback: any fields the failed import did
    find (structured data on a page without a description), with the cleaned
    pasted text as posting text. Fields nothing identified stay blank; the
    posting URL and the other fields are kept."""
    return result.apply_to(record).copy(posting_text=clean_pasted_text(pasted))
