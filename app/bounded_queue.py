"""A queue that drops the oldest item instead of growing without limit."""

import queue


class DropOldQueue(queue.Queue):
    """A bounded event queue for a UI that can be busy.

    `put` never blocks a worker and never raises QueueFull. When the queue
    is full, the oldest item is dropped so the newest state can arrive.
    """

    def __init__(self, maxsize=500):
        super().__init__(maxsize=max(1, int(maxsize)))

    def put(self, item, block=True, timeout=None):
        try:
            super().put(item, block=False)
            return
        except queue.Full:
            pass

        try:
            super().get_nowait()
        except queue.Empty:
            pass

        try:
            super().put(item, block=False)
        except queue.Full:
            pass
