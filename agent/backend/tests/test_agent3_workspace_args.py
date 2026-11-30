"""Tool arguments from models are JSON-ish: `"50"` and `"true"` must not be fatal."""
import pytest

from app.agent3.workspace_tools import ListFiles, Paths, ReadFile


def test_list_accepts_stringified_scalars_and_a_page_size():
    parsed = ListFiles.model_validate({"recursive": "true", "limit": "50"})
    assert parsed.recursive is True and parsed.limit == 50
    assert ListFiles.model_validate({"recursive": "false"}).recursive is False


def test_list_rejects_values_outside_the_bounds():
    for bad in ({"limit": 0}, {"limit": 501}, {"limit": "abc"}):
        with pytest.raises(Exception):
            ListFiles.model_validate(bad)


def test_read_file_accepts_stringified_line_numbers():
    parsed = ReadFile.model_validate({"path": "a.txt", "line_start": "10", "line_count": "20"})
    assert (parsed.line_start, parsed.line_count) == (10, 20)


@pytest.mark.parametrize("value", ["", ".", "./", "work", "work/", "/work", "/work/"])
def test_workspace_root_spellings_normalise_to_relative_root(value):
    assert ListFiles.model_validate({"path": value}).path == ""


def test_native_work_paths_normalise_to_stable_relative_paths():
    assert ReadFile.model_validate({"path": "/work/models/aeroplane.vsp3"}).path == "models/aeroplane.vsp3"
    assert Paths.model_validate({"kind": "paths", "paths": ["/work/a.txt", "./b.txt"]}).paths == ["a.txt", "b.txt"]


def test_paths_outside_the_work_root_are_still_rejected():
    with pytest.raises(Exception):
        ReadFile.model_validate({"path": "/outside/a.txt"})
