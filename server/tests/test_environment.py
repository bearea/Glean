import os

import pytest

from glean.core.environment import load_project_env


def test_project_env_literal_and_explicit_process_env_wins(tmp_path, monkeypatch):
    for name in ["GLEAN_LLM_KEY", "GLEAN_LLM_MODEL"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GLEAN_LLM_MODEL", "process-model")
    path = tmp_path / ".env"
    path.write_text(
        '# synthetic config\nGLEAN_LLM_KEY="literal-$(not-executed)"\nGLEAN_LLM_MODEL=file-model\n'
    )
    path.chmod(0o600)
    load_project_env(path)
    assert (
        os.environ["GLEAN_LLM_KEY"] == "literal-$(not-executed)"
        and os.environ["GLEAN_LLM_MODEL"] == "process-model"
    )
    monkeypatch.delenv("GLEAN_LLM_KEY")


def test_env_rejects_world_readable_symlink_and_foreign_keys(tmp_path):
    path = tmp_path / ".env"
    path.write_text("GLEAN_LLM_KEY=synthetic-fixture\n")
    path.chmod(0o644)
    with pytest.raises(ValueError):
        load_project_env(path)
    path.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        load_project_env(link)
    path.write_text("FOREIGN_SETTING=secret-synthetic\n")
    with pytest.raises(ValueError) as error:
        load_project_env(path)
    assert "secret-synthetic" not in str(error.value)
