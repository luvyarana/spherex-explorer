"""Smoke tests: the package and the Classical V1 science stack import."""

import importlib

import pytest

import spherex_reduction


def test_package_has_version():
    assert spherex_reduction.__version__ == "0.1.0"


@pytest.mark.parametrize("module", ["astropy", "numpy", "scipy", "photutils"])
def test_science_stack_imports(module):
    assert importlib.import_module(module).__version__
