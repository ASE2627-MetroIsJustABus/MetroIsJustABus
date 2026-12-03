"""Module entrypoint for `python -m validator_sim`."""

import sys

from validator_sim.cli import main

if __name__ == "__main__":
    sys.exit(main())
