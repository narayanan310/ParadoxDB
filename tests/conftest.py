"""Treat skipped integration checks as failures in the primary-stack job."""

import os

import pytest


def pytest_sessionfinish(session, exitstatus):
    if os.getenv("PARADOX_REQUIRE_INTEGRATIONS") != "1":
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter and reporter.stats.get("skipped") and exitstatus == pytest.ExitCode.OK:
        reporter.write_line("Primary-stack verification requires all integration tests to run.")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
