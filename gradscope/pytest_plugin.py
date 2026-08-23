"""Optional pytest integration for GradScope health checks."""

import pytest

from .ci import health_result, render_ci_annotations


def pytest_addoption(parser):
    group = parser.getgroup("gradscope")
    group.addoption("--gradscope-run-id", action="store", default=None)
    group.addoption("--gradscope-fail-on-critical", action="store_true", default=False)
    group.addoption("--gradscope-ci-provider", action="store", default="github", choices=("github", "gitlab", "jenkins"))


@pytest.fixture
def gradscope_health(request):
    run_id = request.config.getoption("--gradscope-run-id")
    if not run_id:
        pytest.skip("--gradscope-run-id is required for the gradscope_health fixture")
    return health_result(run_id)


def pytest_sessionfinish(session, exitstatus):
    config = session.config
    run_id = config.getoption("--gradscope-run-id")
    if not run_id or not config.getoption("--gradscope-fail-on-critical"):
        return
    result = health_result(run_id)
    if not result["healthy"]:
        provider = config.getoption("--gradscope-ci-provider")
        terminal = config.pluginmanager.getplugin("terminalreporter")
        if terminal:
            terminal.write_line(render_ci_annotations(result["alerts"], provider))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
