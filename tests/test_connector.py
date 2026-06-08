#!/usr/bin/env python3
import os
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONNECT = ROOT / "connect.py"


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


def copy_connect(work):
    work.mkdir()
    test_connect = work / "connect.py"
    shutil.copy2(CONNECT, test_connect)
    test_connect.chmod(0o755)
    return test_connect


def write_executable(path, text="#!/bin/sh\nexit 0\n"):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def start_fake_socks_server(status_line=b"HTTP/1.1 204 No Content\r\n\r\n"):
    ready = threading.Event()
    errors = []
    seen = {}

    def server():
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        seen["port"] = listener.getsockname()[1]
        ready.set()
        try:
            conn, _addr = listener.accept()
            with conn:
                greeting = conn.recv(3)
                if greeting != b"\x05\x01\x00":
                    raise AssertionError(f"bad SOCKS greeting: {greeting!r}")
                conn.sendall(b"\x05\x00")

                header = conn.recv(4)
                if header != b"\x05\x01\x00\x03":
                    raise AssertionError(f"bad SOCKS request header: {header!r}")
                host_len = conn.recv(1)[0]
                host = conn.recv(host_len).decode("ascii")
                port = int.from_bytes(conn.recv(2), "big")
                seen["target"] = (host, port)
                conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")

                request = conn.recv(4096)
                seen["request"] = request.decode("ascii", errors="replace")
                conn.sendall(status_line)
        except Exception as exc:
            errors.append(exc)
        finally:
            listener.close()

    thread = threading.Thread(target=server, daemon=True)
    thread.start()
    if not ready.wait(2):
        raise AssertionError("fake SOCKS server did not start")
    return seen["port"], seen, errors, thread


class HeadOnlyHandler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(204)
        self.end_headers()

    def log_message(self, _format, *_args):
        pass


def start_http_server():
    server = socketserver.TCPServer(("127.0.0.1", 0), HeadOnlyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/check"


def run_sequence(name, expected):
    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        work = temp / "project"
        test_connect = copy_connect(work)

        fake = temp / "openconnect"
        fake_ocproxy = temp / "ocproxy"
        transcript = temp / "transcript.txt"
        write_executable(fake, FAKE_OPENCONNECT)
        write_executable(fake_ocproxy)
        transcript.write_text("", encoding="utf-8")

        env = os.environ.copy()
        env.update(
            {
                "FAKE_OPENCONNECT_SEQUENCE": name,
                "FAKE_OPENCONNECT_TRANSCRIPT": str(transcript),
                "PKU_VPN_OPENCONNECT": str(fake),
                "PKU_VPN_OCPROXY": str(fake_ocproxy),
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
            raise AssertionError(f"{name}: log was not written beside connect.py")

        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        for secret in ("test-pass", "654321", "2468", "test-user"):
            if secret in log_text:
                raise AssertionError(f"{name}: secret leaked to log: {secret}")
        if "--no-proxy" not in log_text:
            raise AssertionError(f"{name}: openconnect log does not show --no-proxy")


def test_background_uses_watch_command():
    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        test_connect = copy_connect(temp / "project")
        result = subprocess.run(
            [
                "python3",
                "-c",
                (
                    "import importlib.util; "
                    f"spec = importlib.util.spec_from_file_location('connect_under_test', {str(test_connect)!r}); "
                    "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
                    "cmd = mod.tmux_command({'tmux': 'tmux'}); "
                    "raise SystemExit(0 if cmd[-1] == 'watch' else 1)"
                ),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if result.returncode != 0:
            raise AssertionError(
                f"background tmux command does not use watch\nstdout={result.stdout}\nstderr={result.stderr}"
            )


def test_watch_stops_after_repeated_unconnected_exits():
    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        test_connect = copy_connect(temp / "project")
        result = subprocess.run(
            [
                "python3",
                "-c",
                (
                    "import importlib.util; "
                    f"spec = importlib.util.spec_from_file_location('connect_under_test', {str(test_connect)!r}); "
                    "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
                    "calls = []; "
                    "mod.check_programs = lambda config, need_tmux=False: None; "
                    "mod.time.sleep = lambda seconds: None; "
                    "mod.MAX_UNCONNECTED_EXITS = 3; "
                    "mod.RESTART_WAIT_SECONDS = 0; "
                    "mod.run = lambda config, report=None: calls.append(1) or 1; "
                    "status = mod.watch({'proxy_port': '11080'}); "
                    "raise SystemExit(0 if status == 1 and len(calls) == 3 else 1)"
                ),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if result.returncode != 0:
            raise AssertionError(
                f"watch did not stop after repeated unconnected exits\nstdout={result.stdout}\nstderr={result.stderr}"
            )


def main():
    for argv in (
        [str(CONNECT), "--help"],
        ["python3", str(CONNECT), "--help"],
    ):
        subprocess.run(argv, check=True, stdout=subprocess.DEVNULL)

    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        work = temp / "project"
        test_connect = copy_connect(work)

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

    invalid_cases = (
        ("id", "u_test\np_test\n12345\n7890\n12080\n", "ID-card suffix"),
        ("phone", "u_test\np_test\n123456\n789\n12080\n", "phone middle digits"),
        ("port", "u_test\np_test\n123456\n7890\n70000\n", "proxy_port"),
    )
    for label, input_text, expected_text in invalid_cases:
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            test_connect = copy_connect(temp / "project")
            result = subprocess.run(
                [str(test_connect), "init"],
                input=input_text,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
            )
            if result.returncode == 0:
                raise AssertionError(f"{label}: invalid config was accepted")
            if expected_text not in result.stdout + result.stderr:
                raise AssertionError(
                    f"{label}: expected {expected_text!r}\nstdout={result.stdout}\nstderr={result.stderr}"
                )

    with tempfile.TemporaryDirectory() as td:
        temp = Path(td)
        test_connect = copy_connect(temp / "project")
        fake = temp / "openconnect"
        fake_ocproxy = temp / "ocproxy"
        fake_tmux = temp / "tmux"
        write_executable(fake)
        write_executable(fake_ocproxy)
        write_executable(fake_tmux)

        env = os.environ.copy()
        env.update(
            {
                "PKU_VPN_OPENCONNECT": str(fake),
                "PKU_VPN_OCPROXY": str(fake_ocproxy),
                "PKU_VPN_TMUX": str(fake_tmux),
            }
        )
        result = subprocess.run(
            [str(test_connect), "doctor"],
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if result.returncode == 0:
            raise AssertionError("doctor succeeded with missing config")
        if "config is missing" not in result.stdout:
            raise AssertionError(f"doctor did not report missing config\nstdout={result.stdout}")

    port, seen, errors, thread = start_fake_socks_server()
    result = subprocess.run(
        [
            "python3",
            "-c",
            (
                "import importlib.util, sys; "
                f"spec = importlib.util.spec_from_file_location('connect', {str(CONNECT)!r}); "
                "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
                f"raise SystemExit(0 if mod.http_head_via_socks('http://example.test/check', {port})[0] == 204 else 1)"
            ),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=10,
    )
    thread.join(2)
    if result.returncode != 0:
        raise AssertionError(f"SOCKS HTTP test failed\nstdout={result.stdout}\nstderr={result.stderr}")
    if errors:
        raise AssertionError(f"fake SOCKS server failed: {errors[0]}")
    if seen.get("target") != ("example.test", 80):
        raise AssertionError(f"unexpected SOCKS target: {seen.get('target')}")
    if not seen.get("request", "").startswith("HEAD /check HTTP/1.1"):
        raise AssertionError(f"unexpected HTTP request: {seen.get('request')!r}")

    server, direct_url = start_http_server()
    try:
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            test_connect = copy_connect(temp / "project")
            fake_tmux = temp / "tmux"
            write_executable(fake_tmux, "#!/bin/sh\nexit 1\n")
            env = os.environ.copy()
            env["PKU_VPN_TMUX"] = str(fake_tmux)

            result = subprocess.run(
                [str(test_connect), "test", direct_url],
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
            )
    finally:
        server.shutdown()
        server.server_close()
    if result.returncode != 0:
        raise AssertionError(f"direct fallback test failed\nstdout={result.stdout}\nstderr={result.stderr}")
    if "reachable without it" not in result.stdout:
        raise AssertionError(f"direct fallback message missing\nstdout={result.stdout}")

    test_background_uses_watch_command()
    test_watch_stops_after_repeated_unconnected_exits()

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
