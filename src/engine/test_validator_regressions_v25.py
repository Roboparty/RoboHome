"""Retain the final 32 regressions plus decimal proof using v2.5 tests."""
import importlib
import unittest

import geometry_validation as geometry


def load_tests(loader, tests, pattern):
    regression = importlib.import_module('test_validator_contact_samples_v25')
    suite = unittest.TestSuite([loader.loadTestsFromModule(regression)])
    for name in ('test_geometry_validation', 'test_triangle_contact_integration'):
        module = importlib.import_module('engine.tests.' + name)
        suite.addTests(loader.loadTestsFromModule(module))
    return suite
