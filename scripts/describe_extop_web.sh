#!/bin/bash
# Thin wrapper kept for `make docker-stats`: the non-interactive VM VMDK report
# (`esxtop-viz stats`). Reference copy: legacy/bash/describe_extop_web.sh.
exec bash "$(dirname "$0")/esxtop-viz" stats --scope vm "$@"
