from app.agent3.skills import ensure_builtin_skills
from app.agent3.store import AgentStore


def test_builtin_cleanup_preserves_registered_custom_and_symlink_paths(tmp_path):
    store = AgentStore(tmp_path / "agent.db")
    ensure_builtin_skills(store)
    root = tmp_path / "builtin-skills"
    with store._connect() as conn:
        registered = [row[0] for row in conn.execute("SELECT path FROM a3_skills")]
    orphan = root / ("old-method-" + "a" * 16)
    orphan.mkdir()
    custom = root / "custom-method"
    custom.mkdir()
    outside = tmp_path / "user-package"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("user content")
    link = root / ("link-method-" + "b" * 16)
    link.symlink_to(outside, target_is_directory=True)
    ensure_builtin_skills(store)
    assert not orphan.exists()
    assert (
        custom.is_dir() and link.is_symlink() and marker.read_text() == "user content"
    )
    from pathlib import Path

    assert all(Path(path).is_dir() for path in registered)
    with store._connect() as conn:
        assert conn.execute("SELECT count(*) FROM a3_skills").fetchone()[0] == len(
            registered
        )


def test_builtin_cleanup_archives_disabled_history_for_digest_pins(tmp_path):
    store = AgentStore(tmp_path / "agent.db")
    root = tmp_path / "builtin-skills"
    old = root / ("vsp-parameters-" + "0" * 16)
    old.mkdir(parents=True)
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO a3_skills (id, project_id, name, version, path, enabled, digest,"
            " permissions, created_at, state) VALUES ('sk_old', 'reference',"
            " 'vsp-parameters', '0.0.1', ?, 0, 'deadbeefdeadbeef', '[]',"
            " datetime('now'), 'enabled')",
            (str(old),),
        )
    ensure_builtin_skills(store)
    assert old.exists()
    with store._connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM a3_skills WHERE id='sk_old' AND enabled=0 AND state='archived'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT count(*) FROM a3_skills WHERE project_id='reference'"
            " AND name='aircraft-sizing' AND enabled=1"
        ).fetchone()[0] == 1


def test_upgrade_keeps_old_generated_digest_loadable_and_custom_alias_intact(tmp_path):
    import shutil
    from app.agent3 import skills
    store=AgentStore(tmp_path/'agent.db')
    root=tmp_path/'builtin-skills';root.mkdir()
    source=tmp_path/'legacy-aircraft-layout';source.mkdir()
    (source/'SKILL.md').write_text(
        "---\nname: aircraft-layout\ndescription: Legacy layout method.\nversion: 1.0.0\nallowed-tools: []\n---\n"
        "# Legacy Layout\n\nKeep the historical method loadable.\n",
        encoding='utf-8')
    manifest=skills.parse_skill(source/'SKILL.md')
    old=root/f"aircraft-layout-{manifest['digest']}";shutil.copytree(source,old)
    with store._connect() as c:
        c.execute("INSERT INTO a3_skills(id,project_id,name,version,path,enabled,digest,permissions,created_at,state) VALUES('old','reference',?,?,?,?,?,'[]',datetime('now'),'enabled')",('aircraft-layout',manifest['version'],str(old),1,manifest['digest']))
    ensure_builtin_skills(store)
    pinned=skills.load(store,'project','aircraft-layout',digest=manifest['digest'])
    assert pinned and pinned['digest']==manifest['digest']
    alias=skills.load(store,'project','aircraft-layout')
    assert alias['name']=='aircraft-configurations'
    # User-managed package with the same legacy name still takes precedence.
    custom=tmp_path/'custom';shutil.copytree(source,custom)
    skills.install(store,'project',custom);skills.trial(store,'project','aircraft-layout');skills.enable(store,'project','aircraft-layout')
    ensure_builtin_skills(store)
    assert skills.load(store,'project','aircraft-layout')['name']=='aircraft-layout'
