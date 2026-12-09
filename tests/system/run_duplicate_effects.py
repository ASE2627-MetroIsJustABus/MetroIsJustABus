# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""Real post-effect communication failure checks (MET-98 / NFR-022)."""

import argparse
from pathlib import Path

from duplicate_effects import verify

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    verify(parser.parse_args().evidence.resolve())
