#!/bin/bash
# Thin wrapper kept for `make describe-pdisk` (`esxtop-viz stats --scope pdisk`).
# Reference copy: legacy/bash/describe_physical_disk.sh.
exec bash "$(dirname "$0")/esxtop-viz" stats --scope pdisk "$@"
