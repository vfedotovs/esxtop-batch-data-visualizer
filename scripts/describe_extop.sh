#!/bin/bash
# Thin wrapper kept for `make describe` and old habits. The report lives in
# esxtop_visualizer.describe; pass --yes (or ESXTOP_NONINTERACTIVE=1) to skip
# the prompt. Reference copy of the old bash: legacy/bash/describe_extop.sh.
exec bash "$(dirname "$0")/esxtop-viz" describe "$@"
