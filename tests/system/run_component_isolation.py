# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-020 / MET-96: notification outage does not stop consultation or unrelated functions; recovery follows.

uv run tests/system/run_component_isolation.py --evidence docs/testing/nfr-020-component-isolation.json
"""

import argparse
from pathlib import Path

from component_isolation import verify

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    verify(parser.parse_args().evidence.resolve())
