# -*- coding: utf-8 -*-
import unittest

from app import validators as v
from app.specs import EpisodeShotEntry, EpisodeSpec, Level


def _codes(issues):
    return {i.code for i in issues}


class CrossValidatorTest(unittest.TestCase):
    def test_duplicate_shot(self):
        ep = EpisodeSpec(
            schema_version=1,
            episode=2,
            title="t",
            total_seconds=10.0,
            shots=(EpisodeShotEntry("E02_S01", Level.A), EpisodeShotEntry("E02_S01", Level.A)),
        )
        self.assertIn("EPISODE_SHOT_DUPLICATE", _codes(v.validate_episode(ep)))

    def test_missing_dependency(self):
        ep = EpisodeSpec(
            schema_version=1,
            episode=2,
            title="t",
            total_seconds=10.0,
            shots=(EpisodeShotEntry("E02_S01", Level.A, depends_on=("E02_S99",)),),
        )
        self.assertIn("EPISODE_SHOT_DUPLICATE", _codes(v.validate_episode(ep)))

    def test_dependency_cycle(self):
        ep = EpisodeSpec(
            schema_version=1,
            episode=2,
            title="t",
            total_seconds=10.0,
            shots=(
                EpisodeShotEntry("E02_S01", Level.A, depends_on=("E02_S02",)),
                EpisodeShotEntry("E02_S02", Level.A, depends_on=("E02_S01",)),
            ),
        )
        self.assertIn("EPISODE_DEPENDENCY_CYCLE", _codes(v.validate_episode(ep)))

    def test_valid_episode(self):
        ep = EpisodeSpec(
            schema_version=1,
            episode=2,
            title="t",
            total_seconds=10.0,
            shots=(EpisodeShotEntry("E02_S01", Level.A), EpisodeShotEntry("E02_S02", Level.A, depends_on=("E02_S01",))),
        )
        self.assertFalse(v.has_error(v.validate_episode(ep)))

    def test_format_issues(self):
        issues = v.validate_episode(
            EpisodeSpec(schema_version=1, episode=2, title="t", total_seconds=1.0, shots=(EpisodeShotEntry("E02_S01", Level.A), EpisodeShotEntry("E02_S01", Level.A)))
        )
        text = v.format_issues(issues)
        self.assertIn("EPISODE_SHOT_DUPLICATE", text)


if __name__ == "__main__":
    unittest.main()