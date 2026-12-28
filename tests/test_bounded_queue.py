import unittest

from app.bounded_queue import DropOldQueue


class DropOldQueueTests(unittest.TestCase):
    def test_oldest_item_is_dropped_when_full(self):
        events = DropOldQueue(maxsize=2)

        events.put("one")
        events.put("two")
        events.put("three")

        self.assertEqual(events.qsize(), 2)
        self.assertEqual(events.get_nowait(), "two")
        self.assertEqual(events.get_nowait(), "three")

    def test_put_never_waits_for_a_reader(self):
        events = DropOldQueue(maxsize=1)

        for number in range(100):
            events.put(number)

        self.assertEqual(events.get_nowait(), 99)


if __name__ == "__main__":
    unittest.main()
