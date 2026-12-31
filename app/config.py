"""Installation-level paths. Values and account identities live outside the release."""
import os
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("DOT_RELAY_CONFIG_DIR", Path.home()/".config"/"dot-relay"))
STATE_DIR = Path(os.environ.get("DOT_RELAY_STATE_DIR", Path.home()/".local/state"/"dot-relay"))
