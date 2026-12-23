# -*- coding: utf-8 -*-
import unittest
from dataclasses import FrozenInstanceError, replace

from app.specs import FrameMode, FramePlan, Level, RoleBinding, StepSpec


class SpecsTest(unittest.TestCase):
    def test_frozen_assignment_raises(self):
        step = StepSpec(index=0, at=0.0, until=1.0, action="wait.duration", target=None)
        with self.assertRaises(FrozenInstanceError):
            step.at = 2.0  # type: ignore[misc]

    def test_frame_plan_ratio_resolve(self):
        plan = FramePlan()
        resolved = plan.resolve(14.5)
        self.assertEqual(len(resolved), 3)
        for got, want in zip(resolved, (1.02, 7.98, 13.49)):
            self.assertAlmostEqual(got, want, places=2)

    def test_frame_plan_explicit_priority(self):
        plan = FramePlan(mode=FrameMode.EXPLICIT, count=2, points=(1.0, 8.0))
        self.assertEqual(plan.resolve(20.0), (1.0, 8.0))

    def test_step_budget(self):
        self.assertAlmostEqual(StepSpec(0, 1.0, 3.0, "x", None).budget, 2.0)
        self.assertEqual(StepSpec(0, 1.0, None, "x", None).budget, 0.0)

    def test_replace_keeps_frozen(self):
        plan = FramePlan()
        plan2 = replace(plan, count=2)
        self.assertEqual(plan2.count, 2)
        self.assertIsInstance(Level.A, Level)
        self.assertEqual(RoleBinding(main="a").sub, None)


if __name__ == "__main__":
    unittest.main()