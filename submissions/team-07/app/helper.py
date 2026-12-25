"""Fixed subprocess protocol: one JSON pair on stdin, integer on stdout."""
import json
import sys

if __name__ == "__main__":
    a, b = json.loads(sys.stdin.readline())
    if "--fail" in sys.argv:
        sys.exit(2)
    print(a + b)
