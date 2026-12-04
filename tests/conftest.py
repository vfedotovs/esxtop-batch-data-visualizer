"""Compatibility shim -- deliberately contains no fixtures or helpers.

Fixtures and helpers live in ``tests/support/*.py``; the repo-root
``conftest.py`` registers every module there as a pytest plugin. This file
only keeps the historical ``from tests.conftest import write_csv`` imports
working by forwarding unknown attributes to the support modules.

Do NOT append fixtures here: put them in a new ``tests/support/<topic>.py``
module (see ``tests/support/README.md``). Keeping this file frozen is what
stops parallel agent branches from rebase-conflicting on it.
"""

import importlib
import pkgutil

import tests.support as _support


def __getattr__(name):
    for info in sorted(pkgutil.iter_modules(_support.__path__), key=lambda i: i.name):
        module = importlib.import_module("tests.support." + info.name)
        if name in vars(module):
            return vars(module)[name]
    raise AttributeError("module 'tests.conftest' has no attribute %r" % name)
