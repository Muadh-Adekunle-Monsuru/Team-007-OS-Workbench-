"""One synthetic addition request arrives on stdin. The reply goes to stdout."""
import json
import sys

request = json.load(sys.stdin)
if request["fail"]:
    sys.exit(2)
print(request["a"] + request["b"])
