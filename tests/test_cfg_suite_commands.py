import sys

from tests.cfg_suite import commands


def test_env_is_added_to_the_environment_not_substituted_for_it(monkeypatch) -> None:
    # A fetch is run with LC_ALL=C so its messages can be matched; it must still
    # see the rest of the caller's environment (PATH, ssh agent, ...).
    monkeypatch.setenv("KEEP_ME", "yes")
    monkeypatch.delenv("LC_ALL", raising=False)

    out = commands.run_command(
        [
            sys.executable,
            "-c",
            "import os; print(os.environ['LC_ALL'], os.environ['KEEP_ME'])",
        ],
        env={"LC_ALL": "C"},
    )

    assert out == "C yes"


def test_a_command_without_env_inherits_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("KEEP_ME", "yes")
    out = commands.run_command(
        [sys.executable, "-c", "import os; print(os.environ['KEEP_ME'])"]
    )
    assert out == "yes"
