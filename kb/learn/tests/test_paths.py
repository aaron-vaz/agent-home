"""Tests for kb/paths.py. Run: python3 -I kb/learn/tests/test_paths.py"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import paths  # noqa: E402


class PathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="paths-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.env = {"HOME": self.home}

    def mk(self, *parts):
        path = os.path.join(self.home, *parts)
        os.makedirs(path)
        return path

    def test_config_dir_new_only(self):
        # Given
        new = self.mk(".config", "mnemosyne")

        # When
        result = paths.config_dir(self.env)

        # Then
        self.assertEqual(result, new)

    def test_config_dir_legacy_only(self):
        # Given
        legacy = self.mk(".config", "agent-home")  # legacy agent-home

        # When
        result = paths.config_dir(self.env)

        # Then
        self.assertEqual(result, legacy)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config", "mnemosyne")))

    def test_config_dir_both_new_wins_and_legacy_untouched(self):
        # Given
        new = self.mk(".config", "mnemosyne")
        legacy = self.mk(".config", "agent-home")  # legacy agent-home
        open(os.path.join(legacy, "learn.json"), "w").close()

        # When
        result = paths.config_dir(self.env)

        # Then
        self.assertEqual(result, new)
        self.assertEqual(os.listdir(legacy), ["learn.json"])

    def test_config_dir_neither_returns_new_and_creates_nothing(self):
        # Given
        # an empty home

        # When
        result = paths.config_dir(self.env)

        # Then
        self.assertEqual(result, os.path.join(self.home, ".config", "mnemosyne"))
        self.assertEqual(os.listdir(self.home), [])

    def test_config_file_joins_the_resolved_dir(self):
        # Given
        self.mk(".config", "agent-home")  # legacy agent-home

        # When
        result = paths.config_file("notify.json", self.env)

        # Then
        self.assertEqual(result, os.path.join(self.home, ".config", "agent-home", "notify.json"))  # legacy agent-home

    def test_state_dir_default_and_legacy(self):
        # Given
        legacy = self.mk(".local", "state", "agent-home")  # legacy agent-home

        # When
        only_legacy = paths.state_dir(self.env)
        new = self.mk(".local", "state", "mnemosyne")
        both = paths.state_dir(self.env)

        # Then
        self.assertEqual(only_legacy, legacy)
        self.assertEqual(both, new)

    def test_state_dir_honours_xdg_state_home(self):
        # Given
        xdg = os.path.join(self.tmp, "xdg")
        os.makedirs(os.path.join(xdg, "agent-home"))  # legacy agent-home
        env = {"HOME": self.home, "XDG_STATE_HOME": xdg}

        # When
        legacy = paths.state_dir(env)
        os.makedirs(os.path.join(xdg, "mnemosyne"))
        new = paths.state_dir(env)

        # Then
        self.assertEqual(legacy, os.path.join(xdg, "agent-home"))  # legacy agent-home
        self.assertEqual(new, os.path.join(xdg, "mnemosyne"))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local")))

    def test_state_dir_without_xdg_ignores_xdg_state_home(self):
        # Given
        xdg = os.path.join(self.tmp, "xdg")
        os.makedirs(os.path.join(xdg, "mnemosyne"))
        env = {"HOME": self.home, "XDG_STATE_HOME": xdg}

        # When
        result = paths.state_dir(env, xdg=False)

        # Then
        self.assertEqual(result, os.path.join(self.home, ".local", "state", "mnemosyne"))

    def test_state_dir_neither_returns_new(self):
        # Given
        # an empty home

        # When
        result = paths.state_dir(self.env)

        # Then
        self.assertEqual(result, os.path.join(self.home, ".local", "state", "mnemosyne"))
        self.assertEqual(os.listdir(self.home), [])

    def clone(self, name):
        root = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(root, "kb"))
        open(os.path.join(root, "kb", "search-kb.sh"), "w").close()
        return root

    def test_root_from_env_order_and_validity(self):
        # Given
        new = self.clone("new")
        old = self.clone("old")
        bogus = os.path.join(self.tmp, "bogus")
        os.makedirs(bogus)

        # When
        both = paths.root_from_env({"MNEMOSYNE_HOME": new, "AGENT_HOME": old})  # legacy agent-home
        legacy = paths.root_from_env({"AGENT_HOME": old})  # legacy agent-home
        invalid_new = paths.root_from_env({"MNEMOSYNE_HOME": bogus, "AGENT_HOME": old})  # legacy agent-home
        none = paths.root_from_env({"MNEMOSYNE_HOME": bogus})

        # Then
        self.assertEqual(both, new)
        self.assertEqual(legacy, old)
        self.assertEqual(invalid_new, old)
        self.assertEqual(none, "")


if __name__ == "__main__":
    unittest.main()
