import unittest

from app.server import Workbench
from test_benchmark import verify_export


class Experiments(unittest.TestCase):
    def test_experiments(self):
        with Workbench(0) as server:
            try:
                server.run_cases(range(19, 26))
                self.check_results(server.results)
            finally:
                server.pool.close()

    def check_results(self, results):
        self.assertEqual(len(results), 7)
        for result in results:
            self.assertTrue(result["passed"], result.get("error"))
        verify_export(results[2], (1, 2, 4, 8))
        race, locks, _, trials, budget, children, samples = [
            r["observed"].get("measurements") for r in results]
        self.assertEqual([r["lost"] for r in race], [100, 0])
        self.assertGreaterEqual(locks[0]["timeouts"], 1)
        self.assertEqual(locks[1]["completed"], 2)
        self.assertEqual({(r["workers"], r["kind"], r["trial"]) for r in trials},
                         {(w, k, t) for w in [1, 4] for k in ["CPU", "File"] for t in [1, 2, 3]})
        self.assertTrue(all(r["elapsed_s"] > 0 and r["cpu_s"] > 0 for r in trials))
        self.assertEqual([r["used_MiB"] for r in budget], [6, 0])
        self.assertEqual([r["exit"] for r in children], [0, 2, 0]*2)
        self.assertEqual({r["phase"] for r in samples}, {"before", "during", "after"})
        self.assertTrue(all(r["rss_MiB"] > 0 and r["cpu_percent"] >= 0 for r in samples))
