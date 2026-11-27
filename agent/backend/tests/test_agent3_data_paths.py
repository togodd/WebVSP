"""Stored paths survive moving the data directory (host ↔ Docker mount)."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.agent3 import skills as skills_module
from app.agent3.store import AgentStore

SKILL = """---
name: vortex-lattice-method
description: Use for VLM sweeps. Test fixture.
---

# Vortex lattice

Read the polar, then compare.
"""


@pytest.fixture()
def moved_store(tmp_path):
    """A store whose rows still carry another machine's absolute prefix."""
    original = tmp_path / "host" / "agent" / ".data"
    current = tmp_path / "container" / "data"
    skill_dir = current / "reference" / "skills" / "vortex-lattice-method"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(SKILL, encoding="utf-8")
    store = AgentStore(current / "agent.db")
    digest = skills_module.parse_skill(skill_dir / "SKILL.md")["digest"]
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_skills (id, project_id, name, version, path, enabled, digest,"
            " permissions, created_at, state) VALUES ('sk_1', 'reference', ?, '1', ?, 1, ?, '[]',"
            " datetime('now'), 'enabled')",
            ("vortex-lattice-method", str(original / "reference" / "skills" / "vortex-lattice-method"),
             digest))
    return store


def test_load_finds_a_skill_after_the_data_directory_moves(moved_store):
    loaded = skills_module.load(moved_store, "p1", "vortex-lattice-method")
    assert loaded is not None
    assert loaded["path"].endswith("/container/data/reference/skills/vortex-lattice-method")
    assert "Vortex lattice" in loaded["body"]


def test_list_reports_the_current_location(moved_store):
    items = [item for item in skills_module.list_skills(moved_store, "p1")
             if item["name"] == "vortex-lattice-method"]
    assert items and items[0]["path"].endswith("/container/data/reference/skills/vortex-lattice-method")
    assert items[0]["description"].startswith("Use for VLM sweeps")


def test_a_genuinely_missing_skill_says_so(moved_store):
    with moved_store._connect() as connection:
        connection.execute("UPDATE a3_skills SET path = '/nowhere/.data/reference/skills/gone'")
    with pytest.raises(ValueError, match="missing from the current data directory"):
        skills_module.load(moved_store, "p1", "vortex-lattice-method")
