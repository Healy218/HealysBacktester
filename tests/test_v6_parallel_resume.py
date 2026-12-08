import json
from pathlib import Path
import pytest

from scripts.resume_v6_short_dte import parallel_jobs, verify_receipt, sha


class Process:
    def __init__(self, code=0):
        self.code = code
        self.polls = 0
        self.stopped = False

    def poll(self):
        self.polls += 1
        return self.code if self.polls > 1 or self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return self.code


def test_four_processes_overlap_and_every_symbol_finishes_once():
    launched, done, sizes = [], [], []
    def launch(symbol):
        launched.append(symbol)
        return Process()
    parallel_jobs(list("ABCDEFG"), launch, done.append, workers=4,
                  available=lambda: True, report=lambda active, pending: sizes.append(len(active)),
                  sleep=lambda _: None)
    assert max(sizes) == 4
    assert launched == list("ABCDEFG")
    assert sorted(done) == launched


def test_failure_stops_siblings_without_launching_more():
    processes = []
    def launch(symbol):
        process = Process(code=1 if symbol == "A" else 0)
        if symbol != "A":
            process.poll = lambda: None
        processes.append(process)
        return process
    with pytest.raises(RuntimeError, match="Symbol A exited 1"):
        parallel_jobs(list("ABCDE"), launch, lambda _: None, workers=4,
                      available=lambda: True, report=lambda *args: None, sleep=lambda _: None)
    assert len(processes) == 4
    assert all(p.stopped for p in processes[1:])


def test_low_memory_waits_before_starting_workers():
    ready, launched = [False], []
    def launch(symbol):
        assert ready[0]
        launched.append(symbol)
        return Process()
    parallel_jobs(["A"], launch, lambda _: None, workers=4, available=lambda: ready[0],
                  report=lambda *args: None, sleep=lambda _: ready.__setitem__(0, True))
    assert launched == ["A"]


def test_resume_rejects_modified_completed_output(tmp_path):
    output, receipt = tmp_path / "rows", tmp_path / "complete.json"
    output.write_text("original")
    receipt.write_text(json.dumps({"outputs": {str(output): sha(output)}}))
    verify_receipt(receipt)
    output.write_text("changed")
    with pytest.raises(ValueError, match="Completed output changed"):
        verify_receipt(receipt)


def test_interrupt_terminates_all_workers():
    processes = []
    def launch(symbol):
        p = Process()
        processes.append(p)
        return p
    def interrupt(_):
        raise InterruptedError("cutoff")
    with pytest.raises(InterruptedError):
        parallel_jobs(list("ABCD"), launch, lambda _: None, workers=4,
                      available=lambda: True, report=lambda *args: None, sleep=interrupt)
    assert all(p.stopped for p in processes)
