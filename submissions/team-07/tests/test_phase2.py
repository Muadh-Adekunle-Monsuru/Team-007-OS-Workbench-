import unittest
from app.server import Workbench, phase2


class PhaseTwo(unittest.TestCase):
    def test_resources(self):
        with Workbench(0) as server:
            server.run_cases(phase2.CASES)
            self.assertEqual(len(server.results), 7)
            for result in server.results:
                with self.subTest(case=result["test"]):
                    self.assertTrue(result["passed"], result.get("error"))
                    data = result["observed"]
                    self.assertEqual(data["used"], 0)
                    self.assertEqual(data["queue"], [])
                    self.assertEqual(data["running"], 0)
                    self.assertEqual(sum(j["state"] == "Failed" for j in data["jobs"]),
                                     int(result["test"] == "T15"))
            self.assertTrue(server.pool.stopped)
            server.command("/reset", dict(workers=2, capacity=10, policy="Priority"), None)
            self.assertFalse(server.pool.closed)
            server.pool.close()
