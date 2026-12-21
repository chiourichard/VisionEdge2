"""Cycle recording policy, independent of the camera encoder and transport."""
from dataclasses import dataclass


@dataclass
class Capture:
    cycle_id: str
    started: float
    result: str | None = None
    clip: object = None
    recording: bool = True


class WorkflowRecording:
    def __init__(self, mode, duration, results, start, stop, finish):
        if mode not in ('seconds', 'end', 'next_start'):
            raise ValueError('Invalid recording stop mode')
        if not 1 <= duration <= 3600:
            raise ValueError('Recording duration must be 1–3600 seconds')
        self.mode = mode
        self.duration = duration
        self.results = frozenset(results)
        if not self.results <= {'PASS', 'FAIL'}:
            raise ValueError('Invalid recording verdict')
        self.start = start
        self.stop = stop
        self.finish = finish
        self.current = None

    def _stop(self, capture):
        if capture.recording:
            capture.clip = self.stop(capture.cycle_id)
            capture.recording = False

    def _finalize(self, capture):
        self._stop(capture)
        self.finish(capture.cycle_id, capture.clip, capture.result,
                    capture.result in self.results)
        self.current = None

    def begin(self, cycle_id, now):
        if self.current:
            if self.current.cycle_id == cycle_id:
                return False
            if self.current.result is None:
                raise RuntimeError('Previous workflow has no terminal result')
            self._finalize(self.current)
        self.start(cycle_id)
        self.current = Capture(cycle_id, now)
        return True

    def tick(self, now):
        capture = self.current
        if capture and self.mode == 'seconds' and now - capture.started >= self.duration:
            self._stop(capture)
            if capture.result is not None:
                self._finalize(capture)

    def end(self, cycle_id, result, now):
        if result not in ('PASS', 'FAIL'):
            raise ValueError('Invalid terminal verdict')
        capture = self.current
        if not capture or capture.cycle_id != cycle_id or capture.result is not None:
            return False
        capture.result = result
        if self.mode == 'end':
            self._finalize(capture)
        else:
            self.tick(now)
        return True

    def interrupt(self):
        if self.current:
            self._finalize(self.current)
