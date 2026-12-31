from app import config

def test_installation_paths_are_separate():
    assert config.STATE_DIR != config.CONFIG_DIR
