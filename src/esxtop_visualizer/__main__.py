"""``python -m esxtop_visualizer`` runs the ``esxtop-viz`` CLI."""

import sys

from .cli import main

sys.exit(main())
