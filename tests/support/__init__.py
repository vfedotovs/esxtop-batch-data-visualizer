"""Shared test support for the esxtop_visualizer suite.

Every module in this package is registered as a pytest plugin by the
repo-root ``conftest.py`` (see ``tests/support/README.md``). To add fixtures
or helpers, create a NEW module here instead of appending to a shared file;
it is picked up automatically, and parallel changes never touch the same
lines.
"""
