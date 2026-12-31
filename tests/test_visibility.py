"""Unit tests for layer visibility (eye switch, in/out range, changes made outside the timeline)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from addon_ae_timeline.core import visibility as vis


def _layer(hide_viewport=False, hide_render=False):
    obj = NS(library=None, hide_viewport=hide_viewport, hide_render=hide_render)
    ae = NS(
        enabled=not hide_viewport, frame_in=1, frame_out=250, auto_in=True, auto_out=True, initialized=True, captured=True,
    )
    vis.capture_visibility(obj, ae)
    obj.ae_timeline = ae
    return obj, ae


def _hidden(obj):
    return obj.hide_viewport, obj.hide_render


class TestVisibility(unittest.TestCase):
    def update(self, obj, ae, in_range=True):
        vis.adopt_outside_changes(obj, ae)
        vis.apply_visibility(obj, ae, in_range)

    def test_out_of_range_hides_in_viewport_and_render_and_comes_back(self) -> None:
        obj, ae = _layer()
        self.update(obj, ae, in_range=False)
        self.assertEqual(_hidden(obj), (True, True))
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (False, False))

    def test_eye_affects_the_render(self) -> None:
        obj, ae = _layer()
        vis.toggle_eye(ae)
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (True, True))
        vis.toggle_eye(ae)
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (False, False))

    def test_opening_the_timeline_changes_nothing(self) -> None:
        for state in ((False, False), (True, False), (False, True), (True, True)):
            obj, ae = _layer(*state)
            self.update(obj, ae)
            self.assertEqual(_hidden(obj), state)

    def test_object_hidden_from_renders_stays_hidden_from_renders(self) -> None:
        obj, ae = _layer(hide_render=True)
        self.update(obj, ae, in_range=False)
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (False, True))

    def test_changes_in_the_outliner_are_kept(self) -> None:
        obj, ae = _layer()
        self.update(obj, ae)
        obj.hide_viewport = True
        obj.hide_render = True
        self.update(obj, ae)
        self.update(obj, ae, in_range=False)
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (True, True))
        obj.hide_render = False
        self.update(obj, ae)
        self.assertEqual(_hidden(obj), (True, False))

    def test_solo_only_hides_layers_of_the_same_kind(self) -> None:
        def layer(kind, solo=False):
            return NS(type=kind, library=None, ae_timeline=NS(solo=solo))

        cube, text, light, camera = layer("MESH", True), layer("FONT"), layer("LIGHT"), layer("CAMERA")
        soloed = vis.soloed_kinds([cube, text, light, camera])
        self.assertEqual([vis.is_soloed_out(o, soloed) for o in (cube, text, light, camera)], [False, True, False, False])
        cube.ae_timeline.solo = False
        self.assertFalse(vis.is_soloed_out(text, vis.soloed_kinds([cube, text, light, camera])))

    def _follow(self, obj, scene) -> None:
        """The range that is only looked at is the one that is stored."""
        ae = obj.ae_timeline
        looked_at = vis.layer_range(ae, scene)
        self.assertEqual(vis.ensure_object_ae_range(obj, scene), looked_at)
        self.assertEqual((ae.frame_in, ae.frame_out), looked_at)

    def test_untrimmed_ends_have_no_limit_and_follow_the_scene(self) -> None:
        obj, ae = _layer()
        scene = NS(frame_start=1, frame_end=250)
        vis.mark_trimmed_ends(ae, scene)
        self.assertTrue(vis.is_in_range(ae, 0) and vis.is_in_range(ae, 900))
        scene.frame_end = 400
        self._follow(obj, scene)
        self.assertEqual((ae.frame_in, ae.frame_out), (1, 400))

    def test_untrimmed_end_stops_at_the_trimmed_one(self) -> None:
        obj, ae = _layer()
        scene = NS(frame_start=1, frame_end=250)
        ae.frame_out = 10
        vis.mark_trimmed_ends(ae, scene)
        scene.frame_start = 20  # the whole layer now lies before the scene
        self._follow(obj, scene)
        self.assertEqual((ae.frame_in, ae.frame_out), (10, 10))
        self.assertFalse(vis.is_in_range(ae, 20))
        scene.frame_start = 1
        self._follow(obj, scene)
        self.assertEqual((ae.frame_in, ae.frame_out), (1, 10))

    def test_trimmed_end_stays_put(self) -> None:
        obj, ae = _layer()
        scene = NS(frame_start=1, frame_end=250)
        ae.frame_out = 20
        vis.mark_trimmed_ends(ae, scene)
        scene.frame_end = 400
        self._follow(obj, scene)
        self.assertEqual(ae.frame_out, 20)
        self.assertTrue(vis.is_in_range(ae, 20))
        self.assertFalse(vis.is_in_range(ae, 21))


if __name__ == "__main__":
    unittest.main()
