"""Regression tests for failure to spawn an optional warm worker."""
import threading

from tradingagents import worker


def test_prestart_broken_pipe_is_handled_and_next_take_can_retry(monkeypatch, caplog):
    attempted = threading.Event()
    original = worker._Worker

    def fail_once(setup):
        attempted.set()
        raise BrokenPipeError(32, "simulated failed pipe during spawn")

    monkeypatch.setattr(worker, "_Worker", fail_once)
    pool = worker.WorkerPool(setup="tests.worker_fakes:scripted")
    try:
        with caplog.at_level("WARNING", logger="tradingagents.worker"):
            pool.replenish()
            assert attempted.wait(5), "background prestart did not attempt to spawn"
            # Ensure prestart thread has finished before assertions/pytest teardown.
            for thread in threading.enumerate():
                if thread.name == "tradingagents-worker-prestart":
                    thread.join(timeout=5)
        assert pool._ready is None
        assert "analysis worker prestart failed" in caplog.text
        # Restore the real constructor; demand-based take() must still be usable.
        monkeypatch.setattr(worker, "_Worker", original)
        borrowed = pool.take(ready_timeout=30)
        assert borrowed.ready
        borrowed.stop()
    finally:
        pool.close()
