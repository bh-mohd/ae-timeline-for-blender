"""Tests of how Blender's window and a render take turns with changing objects (core/render_pause.py)."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from addon_ae_timeline.core import render_pause as pause


class TestRenderPause(unittest.TestCase):
    def setUp(self) -> None:
        self.timers: list = []
        self.app = SimpleNamespace(background=False, timers=SimpleNamespace(
            register=lambda timer, persistent: self.timers.append(timer), unregister=self.timers.remove,
            is_registered=self.timers.__contains__,
        ))
        patch = mock.patch.dict(sys.modules, bpy=SimpleNamespace(app=self.app))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(pause.stop_watching)

    def render(self, change, frames: int = 1) -> threading.Thread:
        def run() -> None:
            for _ in range(frames):
                with pause.window_stands_still():
                    change()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_window_does_nothing_while_something_is_changed(self) -> None:
        pause.watch_renders()
        changing, changes, seen = threading.Event(), [], []

        def change() -> None:
            seen.append(changing.is_set())  # another render is at it
            changing.set()
            time.sleep(0.002)
            changes.append(1)
            changing.clear()

        renders = [self.render(change, frames=15) for _ in range(2)]
        while any(thread.is_alive() for thread in renders):
            for _ in range(20):
                seen.append(changing.is_set())  # the window at work
            self.timers[0]()
        self.assertEqual((len(changes), any(seen)), (30, False))

    def test_render_goes_on_when_the_window_does_not_answer(self) -> None:
        pause.watch_renders()
        changes = []
        with mock.patch.object(pause, "_LONGEST", 0.05):
            started = time.monotonic()
            self.render(lambda: changes.append(1)).join(5.0)
            self.assertGreaterEqual(time.monotonic() - started, 0.04)
        self.assertEqual(changes, [1])
        self.assertEqual(self.timers[0](), 0.5)  # too late: nobody asks any more

    def test_window_goes_on_after_an_error(self) -> None:
        pause.watch_renders()

        def run() -> None:
            with self.assertRaises(ValueError), pause.window_stands_still():
                raise ValueError

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        started = time.monotonic()
        while thread.is_alive():
            self.timers[0]()
        self.assertLess(time.monotonic() - started, 1.0)

    def test_nobody_waits_without_a_window(self) -> None:
        self.app.background = True
        pause.watch_renders()
        self.assertEqual(self.timers, [])
        changes, started = [], time.monotonic()
        self.render(lambda: changes.append(1), frames=100).join(5.0)
        self.assertEqual(len(changes), 100)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_window_looks_often_only_after_it_was_asked(self) -> None:
        pause.watch_renders()
        pause.watch_renders()
        self.assertEqual(len(self.timers), 1)
        look, later = self.timers[0], time.monotonic() + 100.0
        with mock.patch.object(pause.time, "monotonic", return_value=later) as now:
            self.assertEqual(look(), 0.5)
            thread = self.render(lambda: None)
            while thread.is_alive():
                self.assertIn(look(), (0.0, 0.5))
            now.return_value = later + 4.0
            self.assertEqual(look(), 0.0)
            now.return_value = later + 6.0
            self.assertEqual(look(), 0.5)
        pause.stop_watching()
        self.assertEqual(self.timers, [])


if __name__ == "__main__":
    unittest.main()
