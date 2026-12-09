from twisted.internet.defer import CancelledError, Deferred, fail
from twisted.trial.unittest import TestCase
from llmagent.generation_queue import GenerationQueue


class GenerationQueueTests(TestCase):
    def test_limits_fifo_and_results(self):
        for limit in (1, 2, 4):
            queue = GenerationQueue(limit)
            started = []
            def start(index):
                task = Deferred()
                started.append((index, task))
                return task
            results = [queue.submit(lambda i=i: start(i), owner=i) for i in range(7)]
            self.assertEqual(len(started), limit)
            for i, result in enumerate(results):
                self.assertLessEqual(len(queue.active), limit)
                index, task = started[i]
                self.assertEqual(index, i)
                task.callback(index)
                self.assertEqual(self.successResultOf(result), i)
            self.assertFalse(queue.active)

    def test_cancel_shrink_and_failure(self):
        queue = GenerationQueue(2)
        first, second = Deferred(), Deferred()
        first_result = queue.submit(lambda: first)
        queue.submit(lambda: second)
        queue.resize(1)
        first_result.cancel()
        self.failureResultOf(first_result, CancelledError)
        removed = queue.submit(lambda: self.fail("cancelled task started"))
        removed.cancel()
        self.failureResultOf(removed, CancelledError)
        last = queue.submit(lambda: fail(ValueError("provider")))
        second.callback(None)
        self.assertNoResult(last)
        first.callback(None)
        self.failureResultOf(last, ValueError)
        self.assertFalse(queue.active)
