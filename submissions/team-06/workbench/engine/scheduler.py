"""Our own bounded waiting queue.

It holds waiting jobs only. It has no lock of its own: the engine calls it
while holding the engine lock.

FCFS     -> ordered by arrival number.
Priority -> ordered by (priority, arrival number). Lower number = more urgent,
            and equal priorities keep their arrival order (stable).
The scheduler only chooses the next waiting job. It never touches a running job.
"""
from bisect import insort

POLICIES = ("fcfs", "priority")


class BoundedQueue:
    def __init__(self, capacity, policy="fcfs"):
        if policy not in POLICIES:
            raise ValueError(f"unknown policy {policy!r}")
        self.capacity = capacity
        self.policy = policy
        self._items = []  # sorted list of (key, job)

    def __len__(self):
        return len(self._items)

    @property
    def full(self):
        return len(self._items) >= self.capacity

    def push(self, job):
        if self.full:
            raise OverflowError("queue full")
        key = (job.priority, job.arrival) if self.policy == "priority" else (0, job.arrival)
        insort(self._items, (key, job), key=lambda item: item[0])

    def peek(self):
        return self._items[0][1] if self._items else None

    def pop(self):
        return self._items.pop(0)[1]

    def ids(self):
        return [job.id for _, job in self._items]
