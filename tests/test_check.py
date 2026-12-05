"""Truth tests for `workbench check` and the other CLI commands. Run: uv run --with pytest --with pyyaml pytest tests"""
import subprocess
import textwrap
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "bin" / "workbench"


def run(cwd, *args):
    return subprocess.run([str(BIN), *args], cwd=cwd, capture_output=True, text=True)


def project(tmp_path, yaml_text):
    (tmp_path / "workbench").mkdir()
    (tmp_path / "workbench" / "decisions.yaml").write_text(textwrap.dedent(yaml_text))
    return tmp_path


GOOD = """
    board: {root: workbench%s}
    groups: [{id: a, prefix: A, title: A}]
    decisions:
      - {id: A1, title: t, question: q, status: open, options: [{key: x}], rec: x}
"""


def test_clean_project_passes(tmp_path):
    r = run(project(tmp_path, GOOD % ""), "check")
    assert r.returncode == 0, r.stdout + r.stderr


def test_project_checks_run_and_fail_on_nonzero(tmp_path):
    p = project(tmp_path, GOOD % ", checks: ['echo ran > ran.txt', 'echo broken >&2; exit 3']")
    r = run(p, "check")
    assert r.returncode == 1
    assert (p / "ran.txt").exists()                      # every command runs from the project root
    assert "exit 3" in r.stdout and "broken" in r.stdout
    assert "echo ran" not in r.stdout                    # the passing one is not reported


def test_project_checks_all_pass(tmp_path):
    assert run(project(tmp_path, GOOD % ", checks: ['true']"), "check").returncode == 0


def test_empty_decisions_key_does_not_crash(tmp_path):
    r = run(project(tmp_path, "board: {root: workbench}\ndecisions:\n"), "check")
    assert "Traceback" not in r.stderr and r.returncode == 0


def test_option_without_key_and_string_depends_are_reported(tmp_path):
    r = run(project(tmp_path, """
        board: {root: workbench}
        decisions:
          - {id: A1, title: t, question: q, options: [{label: no key}], rec: x, depends: A2}
    """), "check")
    assert "Traceback" not in r.stderr
    assert "every option needs a key" in r.stdout and "unknown A2" in r.stdout


def test_bad_yaml_is_a_message(tmp_path):
    r = run(project(tmp_path, "board: [unclosed\n"), "check")
    assert r.returncode == 1 and "Traceback" not in r.stderr and "YAML" in r.stdout


def test_deferred_id_must_exist(tmp_path):
    p = project(tmp_path, GOOD % "")
    (p / "README.md").write_text("# x\n\n## Later\n\n- [ ] V2.1 something\n")
    (p / "workbench" / "builds").mkdir()
    (p / "workbench" / "builds" / "n.md").write_text("- [~] a (deferred V2.1)\n- [~] b (deferred V2.9)\n")
    r = run(p, "check")
    assert "V2.9" in r.stdout and "V2.1," not in r.stdout and r.returncode == 1


def test_answers_on_missing_note_fails(tmp_path):
    r = run(project(tmp_path, GOOD % ""), "answers", "workbench/builds/nope.md")
    assert r.returncode != 0 and "no such note" in r.stderr + r.stdout


def test_root_found_from_subdirectory(tmp_path):
    p = project(tmp_path, GOOD % "")
    (p / "src").mkdir()
    assert run(p / "src", "root").stdout.strip() == "workbench"
    assert run(p / "src", "check").returncode == 0
