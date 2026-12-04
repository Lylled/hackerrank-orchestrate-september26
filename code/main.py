"""Buy or Wait? entry point: python code/main.py [--data-dir dataset] [--output output.csv]."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from buyorwait import config  # noqa: E402
from buyorwait.pipeline import run  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Decide pay / plan / wait for every request.")
    parser.add_argument("--data-dir", type=Path, default=config.DEFAULT_DATA_DIR)
    parser.add_argument("--output", type=Path, default=config.DEFAULT_OUTPUT)
    parser.add_argument("--requests-file", default="requests.csv")
    parser.add_argument("--no-model", action="store_true", help="skip message/image extraction")
    args = parser.parse_args()
    result = run(args.data_dir, args.output, args.requests_file, use_model=not args.no_model)
    print(f"wrote {len(result.rows)} rows to {args.output}; review entries: {len(result.review)}; "
          f"run files: {result.run_dir}")


if __name__ == "__main__":
    main()
