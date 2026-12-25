import unittest
from app.server import Workbench


def verify_export(result, counts=(1, 2, 4)):
    if not result["passed"]:
        raise AssertionError(result.get("error"))
    data = result["observed"]
    if len(data["runs"]) != 3*len(counts) or len(data["medians"]) != len(counts):
        raise AssertionError("Incomplete trial set")
    for workers, summary in zip(counts, data["medians"]):
        rows = [r for r in data["runs"] if r["workers"] == workers]
        if summary["workers"] != workers or [r["trial"] for r in rows] != [1, 2, 3]:
            raise AssertionError("Incorrect worker grouping")
        for row in rows:
            trace = row["trace"]
            events = trace["events"]
            queued = [e for e in events if e["event"] == "Queued"]
            started = [e for e in events if e["event"] == "Running"]
            done = [e for e in events if e["event"] == "Completed"]
            release, = [e["ms"] for e in events if e["event"] == "Dispatch released"]
            ids = [e["id"] for e in queued]
            if (len(ids) != 12 or len(set(ids)) != 12 or
                    ids != [e["id"] for e in started] or
                    sorted(ids) != sorted(e["id"] for e in done) or
                    any(e["duration"] != 250 or e["ms"] > release for e in queued) or
                    started[0]["ms"] < release or trace["settings"]["capacity"] != 100 or
                    trace["settings"]["workers"] != workers or trace["settings"]["policy"] != "FCFS"):
                raise AssertionError("Protocol violation")
            elapsed = (done[-1]["ms"] - release) / 1000
            wait = sum(e["ms"] - release for e in started) / 12
            for key, value in zip(("elapsed_s", "jobs_per_s", "mean_wait_ms"),
                                  (elapsed, 12 / elapsed, wait)):
                if abs(row[key] - value) > 1e-8:
                    raise AssertionError(key)
                if summary[key] != sorted(r[key] for r in rows)[1]:
                    raise AssertionError("Incorrect median")


class BenchmarkTest(unittest.TestCase):
    def test_t17(self):
        with Workbench(0) as server:
            try:
                server.run_cases([17])
                verify_export(server.results[0])
            finally:
                server.pool.close()
