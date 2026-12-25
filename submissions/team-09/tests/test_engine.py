"""Unit tests for the engine, and proof that the test verdicts can fail.

Run from the project folder: python -m unittest discover -s tests
"""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workbench import analysis, export, resources  # noqa: E402
from workbench.engine import Engine, Settings  # noqa: E402
from workbench.jobs import InvalidJob, parse_request  # noqa: E402
from workbench.manager import Busy, Workbench  # noqa: E402
from workbench.testcenter import TestCenter  # noqa: E402


def wait_job(ms=1, **extra):
    return {"type": "wait", "params": {"ms": ms}, **extra}


class RequestChecks(unittest.TestCase):
    def test_bad_requests_are_refused(self):
        bad = [None, [], {}, {"type": "nope"}, {"type": ["wait"]}, wait_job(-1), wait_job(1.5), wait_job(True),
               wait_job("5"), wait_job(60_001), wait_job(priority=-1), wait_job(units=-1), wait_job(tag=5),
               {"type": "wait", "params": {"ms": 1, "extra": 1}}, {"type": "wait", "params": []},
               {"type": "child", "params": {"numbers": []}}, {"type": "child", "params": {"numbers": ["7"]}},
               {"type": "child", "params": {"exit_code": 256}}, {"type": "locks", "params": {"order": "AA"}},
               {"type": "file", "params": {"text": ""}}]
        for request in bad:
            with self.subTest(request=request), self.assertRaises(InvalidJob):
                parse_request(request)

    def test_settings_are_checked(self):
        for change in ({"workers": 0}, {"workers": 33}, {"capacity": 0}, {"policy": "random"}, {"budget": "4"}):
            with self.subTest(change=change), self.assertRaises(InvalidJob):
                Settings().changed(change)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engines = []

    def tearDown(self):
        for engine in self.engines:
            engine.close()
        self.folder.cleanup()

    def engine(self, **settings):
        engine = Engine(f"U-{len(self.engines) + 1}", Settings(**settings), Path(self.folder.name) / str(len(self.engines)))
        self.engines.append(engine)
        return engine

    def test_many_clients_lose_nothing(self):
        engine = self.engine(workers=8, capacity=1000)
        clients = [threading.Thread(target=lambda: [engine.submit(wait_job(0)) for _ in range(100)]) for _ in range(8)]
        for c in clients:
            c.start()
        for c in clients:
            c.join()
        engine.wait_idle()
        events = engine.trace.events()
        self.assertEqual(len(analysis.named(events, "job.completed")), 800)
        self.assertEqual(analysis.lifecycle_problems(events), [])
        self.assertLessEqual(analysis.peak_running(events), 8)

    def test_a_crashing_job_does_not_kill_its_worker(self):
        engine = self.engine(workers=1)
        with mock.patch("workbench.engine.run_job", side_effect=RuntimeError("boom")):
            _, broken = engine.submit(wait_job(units=2))
            engine.wait_idle()
        _, fine = engine.submit(wait_job())
        engine.wait_idle()
        self.assertEqual((broken.state, broken.error, fine.state), ("Failed", "RuntimeError: boom", "Completed"))
        self.assertEqual(engine.snapshot()["budget_used"], 0)

    def test_a_blocked_head_is_not_overtaken(self):
        engine = self.engine(workers=3, budget=4)
        _, first = engine.submit(wait_job(units=3, hold=True))
        engine.trace.wait_for(lambda e: e["event"] == "job.held")
        engine.submit(wait_job(units=2, tag="big"))
        engine.submit(wait_job(units=0, tag="small"))
        time.sleep(0.05)
        self.assertEqual(len(engine.snapshot()["waiting"]), 2)
        engine.release(first.id)
        engine.wait_idle()
        self.assertEqual([r["job"] for r in analysis.dispatch_log(engine.trace.events())], ["J001", "big", "small"])

    def test_stop_with_closed_gate_and_held_job_still_drains(self):
        engine = self.engine(workers=2)
        engine.submit(wait_job(hold=True))
        engine.trace.wait_for(lambda e: e["event"] == "job.held")
        engine.set_dispatch(False)
        engine.submit(wait_job())
        engine.close(5)
        self.assertEqual(len(analysis.named(engine.trace.events(), "job.completed")), 2)

    def test_stop_twice_is_harmless(self):
        engine = self.engine()
        engine.request_stop()
        engine.request_stop()
        engine.wait_stopped(5)
        self.assertEqual(len(analysis.named(engine.trace.events(), "engine.stopped")), 1)


class VerdictsCanFail(unittest.TestCase):
    """Break the service on purpose. The matching published test must then fail."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.bench = Workbench(self.folder.name)
        self.tests = TestCenter(self.bench)

    def tearDown(self):
        self.bench.shutdown()
        self.folder.cleanup()

    def failed_checks(self, test_id):
        result = self.tests.run([test_id])[0]
        self.assertFalse(result["passed"], f"{test_id} passed although the service was broken")
        return [c["name"] for c in result["checks"] if not c["ok"]]

    def test_t11_notices_a_missing_lock(self):
        def unlocked_add(counter, times):
            for _ in range(times // 1000):
                old = counter._value
                time.sleep(0)                          # let another worker in between read and write
                counter._value = old + 1000
        with mock.patch.object(resources.SharedCounter, "add", unlocked_add):
            self.assertIn("The final value is 100,000 in all three runs", self.failed_checks("T11"))

    def test_t12_notices_mixed_lines(self):
        def careless_append(sink, record):
            with open(sink.path, "a", encoding="utf-8") as handle:
                handle.write(str(record))
        with mock.patch.object(resources.FileSink, "append", careless_append):
            self.assertIn("Exactly 30 lines, all valid JSON", self.failed_checks("T12"))

    def test_t13_notices_a_wrong_lock_order(self):
        def as_requested(locks, requested, on_event):
            for name in reversed(locks.ORDER):
                on_event("lock.requested", resource=name)
                locks._locks[name].acquire()
                on_event("lock.acquired", resource=name)
        with mock.patch.object(resources.OrderedLocks, "acquire", as_requested):
            self.assertIn("Both jobs always locked A before B", self.failed_checks("T13"))

    def test_t10_notices_a_wrong_dispatch_order(self):
        def newest_first(engine):
            return engine._waiting[-1] if engine._waiting and engine._dispatch_open else None
        with mock.patch.object(Engine, "_head", newest_first):
            self.assertIn("Dispatch order is A, then C, D, B", self.failed_checks("T10"))

    def test_t07_notices_polling(self):
        real_wait = threading.Condition.wait
        def polling_wait(condition, timeout=None):
            return real_wait(condition, 0.1 if timeout is None else timeout)
        with mock.patch.object(threading.Condition, "wait", polling_wait):
            self.assertIn("No wake-up during 3 idle seconds", self.failed_checks("T07"))

    def test_a_crashing_case_is_a_failed_case(self):
        with mock.patch.object(Engine, "submit", side_effect=RuntimeError("boom")), mock.patch("traceback.print_exc"):
            self.failed_checks("T01")
        self.assertEqual(self.tests.results["T01"]["error"], "RuntimeError: boom")
        self.assertIsNone(self.bench.owner)

    def test_settings_are_locked_while_jobs_are_unfinished(self):
        engine = self.bench.new_run(Settings())
        _, job = engine.submit(wait_job(hold=True))
        with self.assertRaises(Busy):
            self.bench.configure({"workers": 2})
        engine.release(job.id)
        engine.wait_idle()
        self.assertEqual(self.bench.configure({"workers": 2}).settings.workers, 2)

    def test_shutdown_waits_for_every_accepted_job(self):
        engine = self.bench.new_run(Settings(workers=1))
        for _ in range(3):
            engine.submit(wait_job(200))
        with self.assertRaises(TimeoutError):
            self.bench.close_engine(0.1)               # a limit gives up, so shutdown must not have one
        with mock.patch.object(Engine, "wait_stopped", autospec=True, side_effect=Engine.wait_stopped) as wait:
            self.bench.shutdown()
        wait.assert_called_once_with(engine, None)
        self.assertEqual(len(analysis.named(engine.trace.events(), "job.completed")), 3)

    def test_results_survive_a_restart(self):
        self.tests.run(["T02"])
        again = TestCenter(self.bench)
        self.assertTrue(again.results["T02"]["passed"])


class ExportTests(unittest.TestCase):
    def test_private_values_are_removed(self):
        with mock.patch.object(export, "_private_values", return_value=[(r"D:\\homes\\ada", "<home>"),
                                                                        (r"(?<![A-Za-z0-9_])ada(?![A-Za-z0-9_])", "<user>")]):
            self.assertEqual(export.sanitize(r"D:\homes\ada\x by Ada, not Canada"), r"<home>\x by <user>, not Canada")

    def test_unrun_tests_stay_visible(self):
        lines = export.results_csv({}).splitlines()
        self.assertEqual(len(lines), 26)
        self.assertTrue(all(",not run," in line for line in lines[1:]))


if __name__ == "__main__":
    unittest.main()
