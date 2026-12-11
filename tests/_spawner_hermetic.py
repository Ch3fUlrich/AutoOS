"""Portable fixtures for the spawner suite."""
from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock


def symlink_fixture(target, link):
    """Run link tests wherever the account can create a real symlink."""
    try:
        os.symlink(target, link)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            raise unittest.SkipTest("Windows symlink creation privilege unavailable") from exc
        raise


def stage_git_symlink(git, name, target):
    """Create the index entry even without Windows symlink creation privileges."""
    oid = subprocess.run(git + ["hash-object", "-w", "--stdin"], input=target,
                         capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(git + ["update-index", "--add", "--cacheinfo", "120000", oid, name],
                   check=True)


def seed_private_record(server, run_id, record):
    """Test status readers independently of the POSIX process-group writer."""
    os.makedirs(server.kill_store_dir(), exist_ok=True)
    server._write_json(server.kill_store_path(run_id), record)


def wait_for_dry_run_exit(case, server, directory):
    deadline = time.monotonic() + 60
    while (record := server._read_json(os.path.join(directory, "exit.json"))) is None:
        case.assertLess(time.monotonic(), deadline, "dry run never wrote exit.json")
        time.sleep(0.1)
    case.assertEqual(record["rc"], 0, record)
    if os.name == "nt":
        # run_job reopens output.log for the fallback check after writing exit.json.
        pid = server._read_json(os.path.join(directory, "job.json"))["pid"]
        while server.agent._pid_alive(pid):
            case.assertLess(time.monotonic(), deadline, "dry runner still holds its run directory")
            time.sleep(0.1)


def fake_key_environment(case):
    """Fence in-process fake key lookups and restore the caller's environment."""
    patch = mock.patch.dict(os.environ, {
        "AUTOOS_OMNIROUTE_URL": "https://gateway.example.invalid",
        "AUTOOS_HOST_NAME": "test-only",
    })
    patch.start()
    case.addCleanup(patch.stop)
    os.environ.pop("AUTOOS_NO_KEY_FILES", None)


def keyless_plan_ignores_fake_file(case, agent):
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp, "configuration")
        config.mkdir()
        (config / "api-keys.yml").write_text(
            "omniroute_server: test-only-fake\nomniroute: test-only-fake\n",
            encoding="utf-8")
        key_files = agent.key_files
        with mock.patch.dict(os.environ, {"AUTOOS_NO_KEY_FILES": "1"}):
            case.assertEqual(agent.key_files(tmp), [])
        with mock.patch.dict(os.environ):
            os.environ.pop("AUTOOS_NO_KEY_FILES", None)
            case.assertEqual(agent.key_files(tmp), [str(config / "api-keys.yml")])
        with mock.patch.object(agent, "key_files", lambda root: key_files(tmp)):
            r = case._dry(key=False)
        case.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        case.assertIn("--model %s" % agent.DEFAULT_FREE_MODEL, r.stdout)
        case.assertNotIn("AUTOOS_OMNIROUTE_KEY", case._env_line(r))
