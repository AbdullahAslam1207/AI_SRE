"""Command-line entry point: `aisre ...`.

Subcommands (`api`, `worker`, `chaos`) are added in later phases.
"""

import utils.http_session
import utils.transport
import utils.session
import argparse
from importlib.metadata import version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aisre",
        description="AI Site Reliability Engineer built on a durable workflow engine.",
    )
    parser.add_argument("--version", action="version", version=f"aisre {version('aisre')}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
