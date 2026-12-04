#!/usr/bin/env python3
"""
CLI wrapper for esxtop_visualizer.visualizer module.
Maintains backward compatibility with existing Makefile workflows.

Usage:
    ./scripts/visualize_data.py <data_file> [-o output] [-s scale] [--no-show]
        [--format png|svg] [--size WIDTHxHEIGHT] [--width W] [--height H]
        [--reference-lines | --no-reference-lines]
"""

import argparse
import sys
from pathlib import Path

# Add src/ to path for development mode (allows running without installation)
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from esxtop_visualizer.visualizer import visualize


def main():
    parser = argparse.ArgumentParser(
        description="Plot time series data from esxtop .data files"
    )
    parser.add_argument("data_file", help="Input .data file with timestamp: value format")
    parser.add_argument(
        "-o", "--output",
        help="Save chart to this file (png or svg; default format follows the suffix)"
    )
    parser.add_argument(
        "-s", "--scale",
        type=float,
        default=1.0,
        help="Scale factor for values (default: 1.0)"
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="Don't display the chart (use with --output)"
    )
    parser.add_argument(
        "-t", "--title",
        help="Custom chart title (overrides auto-detected title from .meta file)"
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=("png", "svg"),
        help="Image format when saving (default: taken from --output, else png)"
    )
    parser.add_argument(
        "--width",
        type=float,
        help="Chart width in inches (default: 12)"
    )
    parser.add_argument(
        "--height",
        type=float,
        help="Chart height in inches (default: 6)"
    )
    parser.add_argument(
        "--size",
        help="Chart size as WIDTHxHEIGHT inches (e.g. 12x6); alternative to --width/--height"
    )
    ref = parser.add_mutually_exclusive_group()
    ref.add_argument(
        "--reference-lines",
        dest="reference_lines",
        action="store_true",
        help="Draw annotated min, max and average lines (the default)"
    )
    ref.add_argument(
        "--no-reference-lines",
        dest="reference_lines",
        action="store_false",
        help="Do not draw min, max and average reference lines"
    )
    parser.set_defaults(reference_lines=True)

    args = parser.parse_args()

    try:
        show = not args.no_show
        visualize(
            args.data_file,
            args.scale,
            args.output,
            show,
            args.title,
            fmt=args.fmt,
            size=args.size,
            width=args.width,
            height=args.height,
            reference_lines=args.reference_lines,
        )

    except FileNotFoundError:
        print(f"Error: File '{args.data_file}' not found.", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"An error occurred: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
