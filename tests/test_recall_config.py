import pytest

from cairnkit.config import config_problems, load_config, repair_config


@pytest.mark.parametrize("key", ["proactive_recall", "thoughts"])
def test_recall_requires_explicit_boolean(tmp_path, key):
    assert load_config(tmp_path)[key] is False
    path = tmp_path / "config.toml"
    path.write_text(f"{key} = true\n")
    assert load_config(tmp_path)[key] is True
    path.write_text(f'{key} = "true"\n')
    assert load_config(tmp_path)[key] is False
    assert key in str(config_problems(tmp_path))
    repair_config(tmp_path)
    assert config_problems(tmp_path) == ([], [])


def test_init_opt_ins_are_top_level_settings(tmp_path):
    from cairnkit.init import CONFIG

    path = tmp_path / "config.toml"
    path.write_text(
        CONFIG.replace("# proactive_recall", "proactive_recall")
        .replace("# thoughts", "thoughts")
        .replace("# skills_auto_update", "skills_auto_update")
    )
    assert load_config(tmp_path)["proactive_recall"] is True
    assert load_config(tmp_path)["skills_auto_update"] is True
    assert load_config(tmp_path)["thoughts"] is True
