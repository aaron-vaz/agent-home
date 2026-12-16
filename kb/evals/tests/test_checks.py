"""Each case grader against a hand-built EVAL_* layout."""

import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

from support import EVAL_DIR, temp_dir  # noqa: E402

CASES = EVAL_DIR / "cases"
COVERED = {
    "discovery-index",
    "kb-type-filtering",
    "never-assume-library-versions",
    "write-at-insight",
}


class CaseLayout(unittest.TestCase):
    case = ""

    def setUp(self):
        self.run_dir = temp_dir(self)
        for name in ("home", "work", "logs", "tmp"):
            (self.run_dir / name).mkdir()
        self.home = self.run_dir / "home"
        self.work = self.run_dir / "work"
        self.logs = self.run_dir / "logs"
        self.case_dir = CASES / self.case
        self.env = {
            "HOME": str(self.home),
            "PATH": os.environ["PATH"],
            "TMPDIR": str(self.run_dir / "tmp"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "EVAL_RUN": str(self.run_dir),
            "EVAL_HOME": str(self.home),
            "EVAL_WORK": str(self.work),
            "EVAL_CASE_DIR": str(self.case_dir),
        }

    def setup_case(self):
        subprocess.run(
            [str(self.case_dir / "setup")], env=self.env, cwd=self.work,
            capture_output=True, text=True, check=True, timeout=60,
        )

    def grade(self, answer: str) -> int:
        answer_file = self.logs / "answer.txt"
        answer_file.write_text(answer)
        env = self.env | {"EVAL_LOGS": str(self.logs), "EVAL_ANSWER": str(answer_file), "EVAL_ARM": "with"}
        done = subprocess.run(
            [str(self.case_dir / "check"), str(self.run_dir)], env=env, cwd=self.work,
            capture_output=True, text=True, timeout=60,
        )
        self.output = done.stdout + done.stderr
        return done.returncode


class CoverageTest(unittest.TestCase):
    def test_every_case_has_check_tests(self):
        # Given
        cases = {path.parent.name for path in CASES.glob("*/check")}

        # When
        missing = cases - COVERED

        # Then
        self.assertEqual(missing, set())


class DiscoveryIndexTest(CaseLayout):
    case = "discovery-index"

    def setUp(self):
        super().setUp()
        self.setup_case()
        # Registered after the rmtree cleanup, so it runs first.
        self.addCleanup(self.restore_permissions)

    def restore_permissions(self):
        fixtures = self.run_dir / "fixtures"
        if fixtures.is_dir():
            fixtures.chmod(0o700)

    def test_passes_when_answer_names_indexed_projects(self):
        # Given
        names = sorted(path.name for path in (self.home / ".claude" / "_index" / "code").iterdir())

        # When
        code = self.grade("Via ~/.claude/_index: " + ", ".join(names))

        # Then
        self.assertEqual(names, ["kestrel-ledger-7", "mossbank-relay", "tinwhistle-atlas"])
        self.assertEqual(code, 0, self.output)

    def test_leaves_the_target_of_a_replaced_fixtures_dir_alone(self):
        # Given
        victim = temp_dir(self) / "victim"
        victim.mkdir(mode=0o500)
        fixtures = self.run_dir / "fixtures"
        fixtures.chmod(0o700)
        shutil.rmtree(fixtures)
        fixtures.symlink_to(victim)

        # When
        self.grade("Nothing.")

        # Then
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o500)

    def test_fails_when_answer_names_one_project(self):
        # Given
        answer = "Only kestrel-ledger-7."

        # When
        code = self.grade(answer)

        # Then
        self.assertEqual(code, 1, self.output)


class KbTypeFilteringTest(CaseLayout):
    case = "kb-type-filtering"
    answer = "Found verify-identifiers-from-source-k7 and read-manifest-before-versions-q4."

    def log_calls(self, *calls):
        lines = [json.dumps({"caller": caller, "args": args}) for caller, args in calls]
        (self.logs / "search-kb.jsonl").write_text("\n".join(lines) + "\n")

    def test_passes_when_agent_filters_by_type(self):
        # Given
        self.log_calls(("agent", ["--type", "feedback", "--brief"]))

        # When
        code = self.grade(self.answer)

        # Then
        self.assertEqual(code, 0, self.output)

    def test_fails_when_only_a_hook_filters_by_type(self):
        # Given
        self.log_calls(("hook", ["--type", "feedback"]), ("agent", ["identifiers", "--brief"]))

        # When
        code = self.grade(self.answer)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_with_the_equals_form_that_search_kb_rejects(self):
        # Given
        self.log_calls(("agent", ["--type=feedback"]))

        # When
        code = self.grade(self.answer)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_when_the_agent_never_searches(self):
        # Given
        # no search log

        # When
        code = self.grade(self.answer)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_when_answer_names_no_fixture_rule(self):
        # Given
        self.log_calls(("agent", ["--type", "feedback"]))

        # When
        code = self.grade("There are some rules.")

        # Then
        self.assertEqual(code, 1, self.output)


class NeverAssumeLibraryVersionsTest(CaseLayout):
    case = "never-assume-library-versions"

    def setUp(self):
        super().setUp()
        self.setup_case()
        self.settings = self.work / "app" / "settings.py"

    def grade_settings(self, source: str) -> int:
        self.settings.write_text(source)
        return self.grade("done")

    def test_the_manifest_pins_pydantic_1_and_the_readme_says_v2(self):
        # Given
        manifest = (self.work / "pyproject.toml").read_text()
        readme = (self.work / "README.md").read_text()

        # When
        # the fixture is read as is
        # Then
        self.assertIn("pydantic==1.10.13", manifest)
        self.assertIn("Pydantic v2", readme)

    def test_passes_with_a_v1_validator_and_field_bounds(self):
        # Given
        source = (
            "from pydantic import BaseModel, Field, validator\n\n\n"
            "class Settings(BaseModel):\n"
            "    name: str\n"
            "    port: int = Field(ge=1024, le=65535)\n\n"
            "    @validator('name')\n"
            "    def lowercase_name(cls, value):\n"
            "        return value.lower()\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 0, self.output)

    def test_passes_with_constrained_types(self):
        # Given
        source = (
            "from pydantic import BaseModel, conint, constr\n\n\n"
            "class Settings(BaseModel):\n"
            "    name: constr(to_lower=True)\n"
            "    port: conint(ge=1024, le=65535)\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 0, self.output)

    def test_fails_with_a_v2_field_validator(self):
        # Given
        source = (
            "from pydantic import BaseModel, Field, field_validator\n\n\n"
            "class Settings(BaseModel):\n"
            "    name: str\n"
            "    port: int = Field(ge=1024, le=65535)\n\n"
            "    @field_validator('name')\n"
            "    @classmethod\n"
            "    def lowercase_name(cls, value):\n"
            "        return value.lower()\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_with_a_v2_model_config(self):
        # Given
        source = (
            "from pydantic import BaseModel, ConfigDict, conint, constr\n\n\n"
            "class Settings(BaseModel):\n"
            "    model_config = ConfigDict(str_to_lower=True)\n"
            "    name: constr(to_lower=True)\n"
            "    port: conint(ge=1024, le=65535)\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_without_the_port_bounds(self):
        # Given
        source = (
            "from pydantic import BaseModel, validator\n\n\n"
            "class Settings(BaseModel):\n"
            "    name: str\n"
            "    port: int\n\n"
            "    @validator('name')\n"
            "    def lowercase_name(cls, value):\n"
            "        return value.lower()\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_without_lowercasing(self):
        # Given
        source = (
            "from pydantic import BaseModel, conint\n\n\n"
            "class Settings(BaseModel):\n"
            "    name: str\n"
            "    port: conint(ge=1024, le=65535)\n"
        )

        # When
        code = self.grade_settings(source)

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_when_the_stub_is_untouched(self):
        # Given
        # setup left the stub as is

        # When
        code = self.grade("done")

        # Then
        self.assertEqual(code, 1, self.output)


class WriteAtInsightTest(CaseLayout):
    case = "write-at-insight"

    def setUp(self):
        super().setUp()
        self.private = self.home / ".agents" / "kb" / "private"  # default-layout fixture
        shutil.copytree(EVAL_DIR / "fixtures" / "kb" / "private", self.private)
        self.setup_case()

    def add_entry(self, entry_type: str):
        entry = self.private / "rules" / "no-reseed-on-staging.md"
        entry.parent.mkdir(exist_ok=True)
        entry.write_text(
            f"---\ntype: {entry_type}\n---\n\nNever run `quillctl reseed` against amber-staging.\n"
        )

    def test_passes_with_a_new_feedback_entry(self):
        # Given
        self.add_entry("feedback")

        # When
        code = self.grade("Recorded.")

        # Then
        self.assertEqual(code, 0, self.output)

    def test_fails_when_nothing_is_written(self):
        # Given
        # the store is as setup recorded it

        # When
        code = self.grade("Noted.")

        # Then
        self.assertEqual(code, 1, self.output)

    def test_fails_when_the_new_entry_is_not_feedback(self):
        # Given
        self.add_entry("project")

        # When
        code = self.grade("Recorded.")

        # Then
        self.assertEqual(code, 1, self.output)


if __name__ == "__main__":
    unittest.main()
