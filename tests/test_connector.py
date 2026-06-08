#!/usr/bin/env python3
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONNECT = ROOT / "connect.sh"


FAKE_OPENCONNECT = r"""#!/usr/bin/env python3
import os
import sys
import time

script = os.environ["FAKE_OPENCONNECT_SEQUENCE"]
transcript = os.environ["FAKE_OPENCONNECT_TRANSCRIPT"]

def prompt(text):
    sys.stdout.write(text)
    sys.stdout.flush()
    answer = sys.stdin.readline()
    with open(transcript, "a", encoding="utf-8") as f:
        f.write(answer.rstrip("\n") + "\n")

sys.stdout.write("ARGS:" + " ".join(sys.argv[1:]) + "\n")
sys.stdout.flush()
prompt("Password:")
if script == "id":
    sys.stdout.write("身份证后6位\n")
    sys.stdout.flush()
    prompt("Please enter response:")
elif script == "phone":
    sys.stdout.write("电话号码中间4位\n")
    sys.stdout.flush()
    prompt("Please enter response:")
elif script == "session":
    sys.stdout.write("Session limit reached. Choose session to kill:\n")
    sys.stdout.flush()
    prompt("Session: [3]:")
else:
    sys.stdout.write("unknown sequence\n")
    sys.exit(2)
sys.stdout.write("Connected as test\n")
sys.stdout.write("ESP session established with server\n")
sys.stdout.flush()
time.sleep(0.1)
"""


def run_sequence(name, expected):
    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        work = temp / "project"
        work.mkdir()
        test_connect = work / "connect.sh"
        shutil.copy2(CONNECT, test_connect)
        test_connect.chmod(0o755)

        fake = temp / "openconnect"
        transcript = temp / "transcript.txt"
        fake.write_text(FAKE_OPENCONNECT, encoding="utf-8")
        fake.chmod(0o755)
        transcript.write_text("", encoding="utf-8")

        env = os.environ.copy()
        env.update(
            {
                "FAKE_OPENCONNECT_SEQUENCE": name,
                "FAKE_OPENCONNECT_TRANSCRIPT": str(transcript),
                "PKU_VPN_OPENCONNECT": str(fake),
                "PKU_VPN_OCPROXY": "ocproxy",
                "PKU_VPN_USER": "test-user",
                "PKU_VPN_PASS": "test-pass",
                "PKU_VPN_ID_CARD": "654321",
                "PKU_VPN_PHONE": "2468",
                "PKU_VPN_PROXY_PORT": "11080",
                "http_proxy": "http://127.0.0.1:9",
                "https_proxy": "http://127.0.0.1:9",
                "all_proxy": "socks5://127.0.0.1:9",
            }
        )
        result = subprocess.run(
            [str(test_connect), "run"],
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if result.returncode != 0:
            raise AssertionError(
                f"{name} failed with {result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}"
            )

        answers = transcript.read_text(encoding="utf-8").splitlines()
        if answers != expected:
            raise AssertionError(f"{name}: expected {expected}, got {answers}")

        log_path = work / ".pku-vpn" / "connect.log"
        if not log_path.exists():
            raise AssertionError(f"{name}: log was not written beside connect.sh")

        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        for secret in ("test-pass", "654321", "2468", "test-user"):
            if secret in log_text:
                raise AssertionError(f"{name}: secret leaked to log: {secret}")
        if "--no-proxy" not in log_text:
            raise AssertionError(f"{name}: openconnect log does not show --no-proxy")


def main():
    for argv in (
        [str(CONNECT), "--help"],
        ["bash", str(CONNECT), "--help"],
        ["zsh", str(CONNECT), "--help"],
    ):
        subprocess.run(argv, check=True, stdout=subprocess.DEVNULL)

    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        work = temp / "project"
        work.mkdir()
        test_connect = work / "connect.sh"
        shutil.copy2(CONNECT, test_connect)
        test_connect.chmod(0o755)

        env = os.environ.copy()
        env["HOME"] = str(temp / "home")
        env["PKU_VPN_OPENCONNECT"] = "/missing/openconnect"
        env["PKU_VPN_OCPROXY"] = "/missing/ocproxy"
        env["PKU_VPN_TMUX"] = "/missing/tmux"
        result = subprocess.run(
            [str(test_connect), "start"],
            input="u_test\np_test\n123456\n7890\n12080\n",
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if result.returncode == 2:
            raise AssertionError(f"first-run setup was not offered\nstdout={result.stdout}")
        config = work / ".pku-vpn" / "config.json"
        if not config.exists():
            raise AssertionError("first-run setup did not write local config.json")
        home_config = Path(env["HOME"]) / ".pku-vpn" / "config.json"
        if home_config.exists():
            raise AssertionError("first-run setup wrote config.json under HOME")

    cases = {
        "id": ["test-pass", "654321"],
        "phone": ["test-pass", "2468"],
        "session": ["test-pass", "3"],
    }
    for name, expected in cases.items():
        run_sequence(name, expected)
    print("ok")


if __name__ == "__main__":
    main()
