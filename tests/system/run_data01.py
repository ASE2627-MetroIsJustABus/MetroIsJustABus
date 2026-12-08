# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""DATA-01 concurrent fixture verification using the existing disposable deployment."""

import argparse
from pathlib import Path

from data01 import verify

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--confirm-disposable-reset", action="store_true")
    args = parser.parse_args()
    verify(args.evidence.resolve(), confirmed=args.confirm_disposable_reset)
