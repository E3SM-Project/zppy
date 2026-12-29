"""Write the scripts zppy renders for each scenario to a directory.

Run this on two versions of zppy and compare the results with `diff -r`:

    python -m tests.rendering <directory>
"""

import argparse
from pathlib import Path

from tests.rendering.scenarios import write_scenarios


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m tests.rendering",
        description="Write the scripts zppy renders for each scenario.",
    )
    parser.add_argument(
        "output_dir", type=Path, help="a new or empty directory to write to"
    )
    args = parser.parse_args()
    write_scenarios(args.output_dir)


if __name__ == "__main__":
    main()
