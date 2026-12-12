from datetime import date
from pathlib import Path
from app.methodology import (
    sprint_number_for, sprint_range, kanban_state,
    WASTE_CATEGORIES, WIP_LIMIT, KANBAN_COLUMNS,
)


class TestSprint:
    def test_first_sprint(self):
        # 2026-07-06 is the anchor Monday
        assert sprint_number_for(date(2026, 7, 6)) == 1
        assert sprint_number_for(date(2026, 7, 19)) == 1   # last day of sprint 1

    def test_second_sprint(self):
        assert sprint_number_for(date(2026, 7, 20)) == 2

    def test_range_is_two_weeks(self):
        start, end = sprint_range(3)
        assert (end - start).days == 13   # 14-day sprint, inclusive end


class TestKanban:
    """Uses pytest's `tmp_path` fixture so the temp dir is cleaned up
    automatically — no leaked-resource warnings."""

    @staticmethod
    def _make(tmp_path: Path, files: list[str]) -> Path:
        for name in files:
            (tmp_path / name).write_text("{}")
        return tmp_path

    def test_queue_when_empty(self, tmp_path):
        d = self._make(tmp_path, [])
        assert kanban_state(d) == "QUEUE"

    def test_nameplate(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json"])
        assert kanban_state(d) == "NAMEPLATE"

    def test_cold(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json", "raw_resistance.json"])
        assert kanban_state(d) == "COLD"

    def test_hot(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json", "raw_resistance.json",
                                    "raw_coldstart.csv"])
        assert kanban_state(d) == "HOT"

    def test_core_done(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json", "raw_resistance.json",
                                    "raw_coldstart.csv", "raw_operational.csv"])
        assert kanban_state(d) == "CORE_DONE"

    def test_fully_done(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json", "raw_resistance.json",
                                    "raw_coldstart.csv", "raw_operational.csv",
                                    "cycling_test.json"])
        assert kanban_state(d) == "FULLY_DONE"

    def test_verified(self, tmp_path):
        d = self._make(tmp_path, ["nameplate.json", "raw_resistance.json",
                                    "raw_coldstart.csv", "raw_operational.csv",
                                    "cycling_test.json", "expert_grade.json"])
        assert kanban_state(d) == "VERIFIED"


class TestConstants:
    def test_wip_limit_reasonable(self):
        assert 1 <= WIP_LIMIT <= 4

    def test_all_columns_named(self):
        assert len(KANBAN_COLUMNS) == 7
        assert KANBAN_COLUMNS[0] == "QUEUE"
        assert KANBAN_COLUMNS[-1] == "VERIFIED"

    def test_lean_wastes_downtime(self):
        # 8 wastes per Womack/Jones expanded DOWNTIME
        assert set(WASTE_CATEGORIES.keys()) == set("DOWNTIME")
