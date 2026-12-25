import json
import threading
import unittest
from urllib.request import urlopen

from app.server import Workbench


class PhaseOne(unittest.TestCase):
    def test_published_cases(self):
        with Workbench(0) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                server.run_cases(range(1, 11))
                with urlopen(f"http://127.0.0.1:{server.server_port}/export") as response:
                    results = json.load(response)
                self.assertEqual(len(results), 10)
                for number, result in enumerate(results, 1):
                    with self.subTest(case=number):
                        self.assertEqual(result["test"], f"T{number:02}")
                        self.assertTrue(result["passed"], result.get("error"))
                        jobs = result["observed"]["jobs"]
                        intervals = sorted((j[k], delta) for j in jobs
                                           for k, delta in (("start", 1), ("finish", -1)))
                        active = peak = 0
                        for _, delta in intervals:
                            active += delta
                            peak = max(active, peak)
                        self.assertEqual(peak, 3 if number == 5 else 1)
                        self.assertEqual(active, 0)
            finally:
                server.shutdown()
                thread.join()
                server.pool.close()
