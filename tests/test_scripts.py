"""Run the shell scripts against a fake `aws` command: control flow only, not AWS itself."""
import os
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FAKE = r'''#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$*" in
  "sts get-caller-identity"*) echo 111122223333 ;;
  "cloudformation wait"*) [ "$SCENARIO" != delete_fails ]; exit $? ;;
  "ec2 describe-instances"*loadgen*) exit 0 ;;
  "ec2 describe-instances"*)
    [ "$SCENARIO" = api_error ] && exit 254
    [ "$SCENARIO" = leftover ] && printf 'i-0abc\trunning\tarn:aws:lambda:us-east-1:1:capacity-provider:risk-check-cp\n'
    [ "$SCENARIO" = other ] && printf 'i-0zzz\trunning\tsomething-else\n'
    exit 0 ;;
esac
exit 0
'''


def run(tmp_path, script, scenario="clean", answer=None):
    fake = tmp_path / "aws"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    calls = tmp_path / "calls"
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALLS": str(calls), "SCENARIO": scenario}
    env.pop("ASSUME_YES", None)
    if answer is None:
        env["ASSUME_YES"] = "1"
    done = subprocess.run([str(ROOT / script)], env=env, input=answer, capture_output=True, text=True, timeout=60)
    return done, calls.read_text()


@pytest.mark.parametrize("script", ["deploy.sh", "destroy.sh"])
def test_nothing_changes_without_yes(tmp_path, script):
    done, calls = run(tmp_path, script, answer="no\n")
    assert done.returncode == 1
    assert calls.splitlines() == ["sts get-caller-identity --query Account --output text"]


def test_destroy_stops_instances_then_deletes(tmp_path):
    done, calls = run(tmp_path, "destroy.sh")
    assert done.returncode == 0, done.stdout + done.stderr
    assert calls.index("put-function-scaling-config") < calls.index("delete-stack") < calls.index("s3 rb")
    assert "Nothing left" in done.stdout


@pytest.mark.parametrize("scenario,message", [("delete_fails", "STACK DELETE FAILED"),
                                              ("leftover", "LEFT: EC2 managed instances")])
def test_destroy_reports_problems(tmp_path, scenario, message):
    done, _ = run(tmp_path, "destroy.sh", scenario)
    assert done.returncode == 1 and message in done.stdout


def test_unmatched_managed_instance_is_shown(tmp_path):
    done, _ = run(tmp_path, "check-leftovers.sh", "other")
    assert done.returncode == 0 and "WARNING" in done.stdout and "i-0zzz" in done.stdout


def test_failed_check_is_not_reported_as_clean(tmp_path):
    done, _ = run(tmp_path, "check-leftovers.sh", "api_error")
    assert done.returncode != 0 and "Nothing left" not in done.stdout
