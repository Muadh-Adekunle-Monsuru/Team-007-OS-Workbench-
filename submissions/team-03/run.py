"""OS Workbench entry point.

  python run.py                    start the service and dashboard
  python run.py --test all         run T01-T25 in the terminal and export the results
  python run.py --test T05,T06     run selected tests
  python run.py --reset            delete runtime/ and results/
Stop the service with Ctrl+C. Accepted jobs finish first.
"""
import argparse
import os
import signal
import sys
import threading
import webbrowser

from workbench.app import App, reset
from workbench.trace import format_event


def print_events(hub, quiet=False):
    """Follow the event log in the terminal. Runs apart from the workers, so a slow
    terminal cannot slow down a benchmark."""
    seq = 0
    while True:
        seq, events = hub.wait_after(seq, None)
        for e in events:
            if not quiet or e["event"].startswith("TEST_") or (
                    e["event"] == "CHECK" and not e["detail"]["ok"]):
                print(format_event(e), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8504)
    p.add_argument("--test", metavar="IDS", help="'all' or a comma separated list")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--quiet", action="store_true", help="print only test results")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()

    if a.reset:
        reset()
        print("runtime/ and results/ deleted")
        return 0

    app = App(live=not a.test)
    threading.Thread(target=print_events, args=(app.hub, a.quiet), daemon=True).start()

    if a.test:
        ids = [c["id"] for c in app.cases] if a.test == "all" else a.test.upper().split(",")
        app.run_tests(ids, wait=True)
        failed = [i for i in ids if not app.results[i]["pass"]]
        threading.Event().wait(0.2)  # let the printer finish
        print(f"\n{len(ids) - len(failed)} passed, {len(failed)} failed {failed or ''}"
              f"\nresults/test_results.csv and results/test_results.json written")
        return 1 if failed else 0

    from workbench.server import serve
    password = os.environ.get("WORKBENCH_PASSWORD")
    if a.host not in ("127.0.0.1", "localhost") and not password:
        p.error("set WORKBENCH_PASSWORD before listening outside localhost")
    server = serve(app, a.host, a.port, password)
    url = f"http://{a.host}:{a.port}"
    print(f"OS Workbench: {url}   (Ctrl+C to stop)", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    for name in (signal.SIGINT, signal.SIGTERM):  # both mean: finish accepted jobs, then exit
        signal.signal(name, signal.default_int_handler)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nStopping: accepted jobs finish first.", flush=True)
        app.close()
        server.shutdown()
        threading.Event().wait(0.2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
