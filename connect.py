#!/usr/bin/env python3
import argparse
import datetime as _datetime
import getpass
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

try:
    import pexpect
except ImportError:
    pexpect = None


SESSION_NAME = "pku-vpn"
VPN_URL = "vpn.pku.edu.cn"
SCRIPT_PATH = Path(__file__).resolve()
SCRIPT_DIR = SCRIPT_PATH.parent
CONFIG_DIR = SCRIPT_DIR / ".pku-vpn"
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = CONFIG_DIR / "connect.log"
RUNTIME_CONFIG_PATH = CONFIG_DIR / "runtime.json"
POLL_SECONDS = 0.5
START_WAIT_SECONDS = 12
RESTART_WAIT_SECONDS = 5
MAX_UNCONNECTED_EXITS = 3
MAX_LOG_BYTES = 1_000_000

DEFAULT_PROXY_PORT = "11080"
DEFAULT_TEST_URL = "https://its.pku.edu.cn/"
CONFIG_KEYS = ("user", "password", "id_card", "phone", "proxy_port")
SECRET_KEYS = ("user", "password", "id_card", "phone")
PUBLIC_COMMANDS = ("init", "start", "run", "stop", "restart", "status", "logs", "doctor", "test")
INTERNAL_COMMANDS = ("watch",)
ALL_COMMANDS = PUBLIC_COMMANDS + INTERNAL_COMMANDS


class RedactingLogger:
    def __init__(self, log_path, secrets):
        self.log_path = log_path
        self.secrets = [secret for secret in secrets if secret]
        self._file = None

    def __enter__(self):
        ensure_private_dir()
        rotate_log_if_needed(self.log_path)
        try:
            self.log_path.touch(mode=0o600, exist_ok=True)
            os.chmod(self.log_path, 0o600)
        except OSError:
            pass
        self._file = self.log_path.open("a", encoding="utf-8", buffering=1)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._file:
            self._file.close()

    def write(self, data):
        if not data:
            return
        self._file.write(self._redact(data))

    def flush(self):
        self._file.flush()

    def event(self, message):
        stamp = _datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.write(f"\n[{stamp}] {message}\n")

    def _redact(self, data):
        if isinstance(data, bytes):
            text = data.decode("utf-8", errors="replace")
        else:
            text = str(data)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        return text


def ensure_private_dir():
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except OSError:
        pass


def rotate_log_if_needed(log_path):
    try:
        if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
            rotated_path = log_path.with_name(log_path.name + ".old")
            if rotated_path.exists():
                rotated_path.unlink()
            os.replace(log_path, rotated_path)
            os.chmod(rotated_path, 0o600)
    except OSError:
        pass


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON in {path}: {exc}")


def write_private_json(path, data):
    ensure_private_dir()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.write("\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def env_value(name):
    return os.environ.get(name) or None


def base_defaults():
    return {
        "proxy_port": DEFAULT_PROXY_PORT,
        "openconnect": "openconnect",
        "ocproxy": "ocproxy",
        "tmux": "tmux",
        "url": VPN_URL,
    }


def env_overrides():
    mapping = {
        "user": "PKU_VPN_USER",
        "password": "PKU_VPN_PASS",
        "id_card": "PKU_VPN_ID_CARD",
        "phone": "PKU_VPN_PHONE",
        "proxy_port": "PKU_VPN_PROXY_PORT",
        "openconnect": "PKU_VPN_OPENCONNECT",
        "ocproxy": "PKU_VPN_OCPROXY",
        "tmux": "PKU_VPN_TMUX",
        "url": "PKU_VPN_URL",
    }
    overrides = {}
    for key, env_name in mapping.items():
        value = env_value(env_name)
        if value:
            overrides[key] = value
    return overrides


def load_config(runtime_config=None, require_credentials=False):
    config = base_defaults()
    if runtime_config:
        try:
            config.update(json.loads(Path(runtime_config).read_text(encoding="utf-8")))
        except OSError as exc:
            raise SystemExit(f"Could not read runtime config {runtime_config}: {exc}")
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Invalid runtime config {runtime_config}: {exc}")
    else:
        config.update(read_json(CONFIG_PATH))
        config.update(env_overrides())

    validate_config(config, require_credentials=require_credentials)
    return config


def validate_config(config, require_credentials=False):
    try:
        port = int(config.get("proxy_port", ""))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SystemExit("PKU_VPN_PROXY_PORT/proxy_port must be a number between 1 and 65535")

    if require_credentials:
        missing = missing_credentials(config)
        if missing:
            print(f"Missing VPN config: {', '.join(missing)}")
            print(f"Run: {sys.argv[0]} init")
            raise SystemExit(2)
        errors = credential_errors(config)
        if errors:
            raise SystemExit("\n".join(errors))


def validate_credentials_for_doctor(config):
    errors = []
    missing = missing_credentials(config)
    if missing:
        errors.append(f"missing VPN config: {', '.join(missing)}")
    errors.extend(credential_errors(config))
    return errors


def missing_credentials(config):
    return [key for key in ("user", "password", "id_card", "phone") if not config.get(key)]


def credential_errors(config):
    errors = []
    id_card = str(config.get("id_card", ""))
    phone = str(config.get("phone", ""))
    if id_card and not re.fullmatch(r"\d{6}", id_card):
        errors.append("ID-card suffix must be exactly 6 digits")
    if phone and not re.fullmatch(r"\d{4}", phone):
        errors.append("phone middle digits must be exactly 4 digits")
    return errors


def prompt_with_default(label, current="", secret=False):
    default_note = "keep existing" if current and secret else current
    suffix = f" [{default_note}]" if default_note else ""
    if secret:
        value = getpass.getpass(f"{label}{suffix}: ")
    else:
        value = input(f"{label}{suffix}: ")
    if value:
        return value
    return current


def init_config(_config):
    existing = dict(_config)
    existing.update(read_json(CONFIG_PATH))
    new_config = {
        "user": prompt_with_default("PKU username", existing.get("user", "")),
        "password": prompt_with_default("PKU password", existing.get("password", ""), secret=True),
        "id_card": prompt_with_default("ID-card last 6 digits", existing.get("id_card", "")),
        "phone": prompt_with_default("Phone middle 4 digits", existing.get("phone", "")),
        "proxy_port": prompt_with_default(
            "SOCKS proxy port", str(existing.get("proxy_port") or DEFAULT_PROXY_PORT)
        ),
    }
    validate_config(new_config, require_credentials=True)
    write_private_json(CONFIG_PATH, new_config)
    print(f"wrote private config: {CONFIG_PATH}")
    return 0


def resolved_program(program):
    if os.path.sep in program:
        return program
    return shutil.which(program) or program


def resolved_config(config):
    updated = dict(config)
    for key in ("openconnect", "ocproxy", "tmux"):
        updated[key] = resolved_program(updated[key])
    return updated


def dependency_hints(missing):
    hints = []
    if "pexpect" in missing:
        hints.append("python3 -m pip install --user pexpect")
    brew_items = [item for item in ("openconnect", "ocproxy", "tmux") if item in missing]
    if brew_items:
        hints.append("brew install " + " ".join(brew_items))
    if hints:
        return "\nInstall hints:\n  " + "\n  ".join(hints)
    return ""


def check_programs(config, need_tmux=False):
    missing = []
    if pexpect is None:
        missing.append("pexpect")
    required = [config["openconnect"], config["ocproxy"]]
    if need_tmux:
        required.append(config["tmux"])
    missing.extend(program for program in required if shutil.which(program) is None)
    if missing:
        unique = list(dict.fromkeys(missing))
        raise SystemExit(
            f"Missing required dependency: {', '.join(unique)}{dependency_hints(unique)}"
        )


def program_exists(program):
    return shutil.which(program) is not None


def permission_mode(path):
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        return None


def doctor(config):
    exit_code = 0
    print("PKU VPN connector doctor")
    print(f"script: {SCRIPT_PATH}")
    print(f"config dir: {CONFIG_DIR}")
    print(f"python: {sys.executable} ({sys.version.split()[0]})")

    checks = []
    checks.append(("pexpect", pexpect is not None, "install with: python3 -m pip install --user pexpect"))
    for key in ("openconnect", "ocproxy", "tmux"):
        program = config[key]
        checks.append((key, program_exists(program), f"not found: {program}"))

    for label, ok, detail in checks:
        if ok:
            print(f"ok: {label}")
        else:
            print(f"error: {label} - {detail}")
            exit_code = 1

    if CONFIG_PATH.exists():
        print(f"ok: config exists at {CONFIG_PATH}")
        config_mode = permission_mode(CONFIG_PATH)
        if config_mode is not None and config_mode & 0o077:
            print(f"warning: config permissions are {config_mode:03o}; run: chmod 600 {CONFIG_PATH}")
            exit_code = 1
        else:
            print("ok: config permissions are private")
    else:
        print(f"error: config is missing; run: {sys.argv[0]} init")
        exit_code = 1

    if CONFIG_DIR.exists():
        dir_mode = permission_mode(CONFIG_DIR)
        if dir_mode is not None and dir_mode & 0o077:
            print(f"warning: config directory permissions are {dir_mode:03o}; run: chmod 700 {CONFIG_DIR}")
            exit_code = 1
        else:
            print("ok: config directory permissions are private")

    credential_issues = validate_credentials_for_doctor(config)
    if credential_issues:
        for issue in credential_issues:
            print(f"error: {issue}")
        exit_code = 1
    else:
        print("ok: credential fields are present")

    if is_port_listening(config["proxy_port"]):
        print(f"warning: SOCKS port {config['proxy_port']} is already listening")
        exit_code = 1
    else:
        print(f"ok: SOCKS port {config['proxy_port']} is available")

    return exit_code


def openconnect_command(config):
    return [
        config["openconnect"],
        "--protocol=pulse",
        "--no-proxy",
        "--script-tun",
        "--script",
        f"{config['ocproxy']} -D {config['proxy_port']} -g",
        "--user",
        config["user"],
        config["url"],
    ]


def tmux_command(config):
    return [
        config["tmux"],
        "new-session",
        "-d",
        "-s",
        SESSION_NAME,
        sys.executable,
        str(SCRIPT_PATH),
        "--runtime-config",
        str(RUNTIME_CONFIG_PATH),
        "watch",
    ]


def write_runtime_config(config):
    write_private_json(RUNTIME_CONFIG_PATH, resolved_config(config))


def spawn_child(config, logger):
    command = openconnect_command(config)
    logger.event(
        "starting openconnect with --no-proxy and ocproxy SOCKS port "
        f"{config['proxy_port']}"
    )
    child = pexpect.spawn(
        command[0],
        command[1:],
        encoding="utf-8",
        codec_errors="replace",
        timeout=None,
    )
    child.logfile_read = logger
    return child


def send_line(child, logger, value, label, secret=True):
    child.sendline(value)
    if secret:
        logger.event(f"sent {label}: [REDACTED]")
    else:
        logger.event(f"sent {label}: {value}")


def wait_for_completion(child, logger):
    child.expect(pexpect.EOF)
    status = child.wait()
    if status is None:
        status = child.exitstatus
    if status is None and child.signalstatus is not None:
        status = 128 + child.signalstatus
    if status is None:
        status = 1
    logger.event(f"openconnect exited with status {status}")
    return status


def log_supervisor_event(config, message):
    secrets = [str(config.get(key, "")) for key in SECRET_KEYS]
    with RedactingLogger(LOG_PATH, secrets) as logger:
        logger.event(message)


def run(config, report=None):
    if report is None:
        report = {}
    check_programs(config)
    secrets = [str(config.get(key, "")) for key in SECRET_KEYS]

    with RedactingLogger(LOG_PATH, secrets) as logger:
        logger.event("connector run started")
        child = spawn_child(config, logger)
        pending_response = None
        saw_connected = False
        saw_insufficient_config = False

        patterns = [
            re.compile(r"([Pp]assword:|密码[:：])"),
            "Please enter your passcode:",
            re.compile(r"身份证后6位"),
            re.compile(r"(4位缺位电话号码|电话号码中间4位)"),
            re.compile(r"(Please enter response:|验证信息.*:|输入响应.*:)"),
            "Session limit reached. Choose session to kill:",
            re.compile(r"Session:\s*\[([^\]]+)\]:"),
            "Connected as",
            "ESP session established with server",
            "Session authentication will expire",
            "Session terminated by server; exiting.",
            "Insufficient configuration found",
            pexpect.EOF,
        ]

        while True:
            match = child.expect(patterns)

            if match == 0:
                send_line(child, logger, config["password"], "password")
            elif match == 1:
                send_line(child, logger, config["password"], "passcode")
            elif match == 2:
                pending_response = ("ID suffix", config["id_card"])
                logger.event("ID suffix prompt detected")
            elif match == 3:
                pending_response = ("phone digits", config["phone"])
                logger.event("phone digits prompt detected")
            elif match == 4:
                if not pending_response:
                    logger.event("response prompt had no matching credential prompt")
                    terminate_child(child, logger)
                    return 1
                label, value = pending_response
                send_line(child, logger, value, label)
                pending_response = None
            elif match == 5:
                logger.event("session limit prompt detected")
            elif match == 6:
                selected = child.match.group(1)
                send_line(child, logger, selected, "session selection", secret=False)
            elif match == 7:
                report["authenticated"] = True
                logger.event("connected as user")
            elif match == 8:
                if not saw_connected:
                    logger.event("ESP session established; VPN is connected")
                    saw_connected = True
                    report["connected"] = True
            elif match == 9:
                logger.event("session authentication expiry notice received")
            elif match == 10:
                report["terminated_by_server"] = True
                logger.event("session terminated by server")
                terminate_child(child, logger)
                return 1
            elif match == 11:
                saw_insufficient_config = True
                report["insufficient_config"] = True
                logger.event(
                    "ocproxy did not receive VPN IP configuration; this can happen on campus "
                    "networks where PKU resources are already directly reachable"
                )
            elif match == 12:
                if saw_insufficient_config:
                    logger.event(
                        "connection ended after missing VPN configuration; run "
                        "'./connect.py test' to check direct PKU reachability"
                    )
                return wait_for_completion(child, logger)


def watch(config):
    check_programs(config)
    unconnected_exits = 0
    log_supervisor_event(config, "connector watch started")

    try:
        while True:
            report = {}
            started = time.monotonic()
            status_code = run(config, report=report)
            elapsed = time.monotonic() - started
            connected = bool(report.get("connected"))

            try:
                status_code = int(status_code)
            except (TypeError, ValueError):
                status_code = 1

            if connected:
                unconnected_exits = 0
                reason = "after a connected session ended"
            else:
                unconnected_exits += 1
                if unconnected_exits >= MAX_UNCONNECTED_EXITS:
                    log_supervisor_event(
                        config,
                        "connector watch stopping after "
                        f"{unconnected_exits} exits before ESP was established; "
                        "check credentials, prompts, and network reachability",
                    )
                    return status_code or 1
                reason = (
                    f"after exit {unconnected_exits}/{MAX_UNCONNECTED_EXITS} "
                    "before ESP was established"
                )

            log_supervisor_event(
                config,
                f"connector watch restarting in {RESTART_WAIT_SECONDS}s {reason}; "
                f"last status {status_code}, runtime {elapsed:.1f}s",
            )
            time.sleep(RESTART_WAIT_SECONDS)
    except KeyboardInterrupt:
        log_supervisor_event(config, "connector watch stopped by interrupt")
        return 130


def terminate_child(child, logger):
    if not child.isalive():
        return
    try:
        child.terminate(force=False)
        time.sleep(0.5)
        if child.isalive():
            child.terminate(force=True)
    except Exception as exc:
        logger.event(f"failed to terminate child cleanly: {exc}")


def tmux_has_session(tmux):
    result = subprocess.run(
        [tmux, "has-session", "-t", SESSION_NAME],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def start(config):
    check_programs(config, need_tmux=True)
    if tmux_has_session(config["tmux"]):
        print(f"{SESSION_NAME} is already running")
        return 0

    write_runtime_config(config)
    config = resolved_config(config)
    subprocess.run(tmux_command(config), check=True)
    deadline = time.time() + START_WAIT_SECONDS
    while time.time() < deadline:
        state = connection_state(config)
        if state["tmux"] and state["listener"]:
            print(f"connected: tmux session {SESSION_NAME}, SOCKS port {config['proxy_port']}")
            return 0
        if not tmux_has_session(config["tmux"]):
            print(f"{SESSION_NAME} exited during startup; see {LOG_PATH}")
            return 1
        time.sleep(POLL_SECONDS)

    print(f"started tmux session {SESSION_NAME}; still waiting for SOCKS port {config['proxy_port']}")
    print(f"logs: {LOG_PATH}")
    return 0


def stop(config):
    status = 0
    if tmux_has_session(config["tmux"]):
        subprocess.run([config["tmux"], "kill-session", "-t", SESSION_NAME], check=False)
        print(f"stopped tmux session {SESSION_NAME}")
    else:
        print(f"{SESSION_NAME} is not running")

    deadline = time.time() + 5
    while time.time() < deadline:
        if not is_port_listening(config["proxy_port"]):
            return status
        time.sleep(POLL_SECONDS)

    print(f"warning: SOCKS port {config['proxy_port']} is still listening")
    return 1


def restart(config):
    stop(config)
    return start(config)


def status(config):
    state = connection_state(config)
    if state["tmux"] and state["listener"]:
        print(f"connected: tmux session {SESSION_NAME}, SOCKS port {config['proxy_port']}")
        return 0
    if state["tmux"]:
        print(
            f"starting or degraded: tmux session {SESSION_NAME} exists, "
            f"SOCKS port {config['proxy_port']} is not listening"
        )
        print(f"logs: {LOG_PATH}")
        return 1
    if state["listener"]:
        print(
            f"degraded: SOCKS port {config['proxy_port']} is listening, "
            f"but tmux session {SESSION_NAME} is absent"
        )
        return 1
    print("disconnected")
    return 1


def connection_state(config):
    return {
        "tmux": tmux_has_session(config["tmux"]),
        "listener": is_port_listening(config["proxy_port"]),
    }


def is_port_listening(port):
    try:
        port_number = int(port)
    except ValueError:
        return False
    for host in ("127.0.0.1", "::1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(0.25)
        try:
            if sock.connect_ex((host, port_number)) == 0:
                return True
        except OSError:
            pass
        finally:
            sock.close()
    return False


def logs(_config, lines):
    if not LOG_PATH.exists():
        print(f"No log file yet: {LOG_PATH}")
        return 1
    if lines <= 0:
        print(LOG_PATH.read_text(encoding="utf-8", errors="replace"), end="")
        return 0
    try:
        output = subprocess.check_output(["tail", "-n", str(lines), str(LOG_PATH)], text=True)
    except (OSError, subprocess.CalledProcessError):
        content = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        output = "\n".join(content[-lines:])
        if output:
            output += "\n"
    print(output, end="")
    return 0


def socks5_connect(proxy_host, proxy_port, target_host, target_port, timeout):
    sock = socket.create_connection((proxy_host, int(proxy_port)), timeout=timeout)
    sock.settimeout(timeout)
    try:
        sock.sendall(b"\x05\x01\x00")
        response = recv_exact(sock, 2)
        if response != b"\x05\x00":
            raise OSError("SOCKS5 proxy did not accept no-auth negotiation")

        host_bytes = target_host.encode("idna")
        if len(host_bytes) > 255:
            raise OSError("target hostname is too long")
        request = (
            b"\x05\x01\x00\x03"
            + bytes([len(host_bytes)])
            + host_bytes
            + int(target_port).to_bytes(2, "big")
        )
        sock.sendall(request)
        header = recv_exact(sock, 4)
        if header[0] != 5:
            raise OSError("invalid SOCKS5 response")
        if header[1] != 0:
            raise OSError(f"SOCKS5 connect failed with status {header[1]}")

        address_type = header[3]
        if address_type == 1:
            remaining = 4
        elif address_type == 3:
            length = recv_exact(sock, 1)
            remaining = length[0]
        elif address_type == 4:
            remaining = 16
        else:
            raise OSError("invalid SOCKS5 address type")
        recv_exact(sock, remaining + 2)
        return sock
    except Exception:
        sock.close()
        raise


def recv_exact(sock, size):
    chunks = []
    remaining = size
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise OSError("connection closed unexpectedly")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def http_head_via_socks(url, proxy_port, timeout=10):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("test URL must be http:// or https:// with a hostname")

    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    sock = socks5_connect("127.0.0.1", proxy_port, parsed.hostname, target_port, timeout)
    try:
        if parsed.scheme == "https":
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
            sock.settimeout(timeout)

        request = (
            f"HEAD {path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}\r\n"
            "User-Agent: pku-vpn-connector/1.0\r\n"
            "Connection: close\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n" not in response and len(response) < 4096:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk
    finally:
        sock.close()

    status_line = response.split(b"\r\n", 1)[0].decode("iso-8859-1", errors="replace")
    match = re.match(r"HTTP/\d(?:\.\d)?\s+(\d{3})\b", status_line)
    if not match:
        raise OSError("target did not return an HTTP status line")
    return int(match.group(1)), status_line


def http_head_direct(url, timeout=10):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("test URL must be http:// or https:// with a hostname")

    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    sock = socket.create_connection((parsed.hostname, target_port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        if parsed.scheme == "https":
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
            sock.settimeout(timeout)

        request = (
            f"HEAD {path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}\r\n"
            "User-Agent: pku-vpn-connector/1.0\r\n"
            "Connection: close\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n" not in response and len(response) < 4096:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk
    finally:
        sock.close()

    status_line = response.split(b"\r\n", 1)[0].decode("iso-8859-1", errors="replace")
    match = re.match(r"HTTP/\d(?:\.\d)?\s+(\d{3})\b", status_line)
    if not match:
        raise OSError("target did not return an HTTP status line")
    return int(match.group(1)), status_line


def test_connection(config, url):
    state = connection_state(config)
    if not state["tmux"]:
        try:
            status_code, status_line = http_head_direct(url)
        except Exception:
            print(f"not connected: tmux session {SESSION_NAME} is absent")
            print("Run: ./connect.py start")
            return 1
        print(f"ok: {url} returned {status_code} directly")
        print(status_line)
        print("VPN proxy is not running, but the test target is reachable without it.")
        return 0
    if not state["listener"]:
        print(f"not connected: SOCKS port {config['proxy_port']} is not listening")
        print(f"logs: {LOG_PATH}")
        return 1

    try:
        status_code, status_line = http_head_via_socks(url, config["proxy_port"])
    except Exception as exc:
        print(f"test failed: could not reach {url} through SOCKS port {config['proxy_port']}")
        print(f"error: {exc}")
        print(f"logs: {LOG_PATH}")
        return 1

    print(f"ok: {url} returned {status_code} through SOCKS port {config['proxy_port']}")
    print(status_line)
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description="PKU VPN connector")
    parser.add_argument("--runtime-config", help=argparse.SUPPRESS)
    command_metavar = "{" + ",".join(PUBLIC_COMMANDS) + "}"
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        metavar=command_metavar,
    )
    parser.add_argument("-n", "--lines", type=int, default=120, help="lines for logs command")
    parser.add_argument(
        "test_url",
        nargs="?",
        default=DEFAULT_TEST_URL,
        help="URL for test command",
    )
    args = parser.parse_args(argv)
    if args.command not in ALL_COMMANDS:
        choices = ", ".join(repr(command) for command in PUBLIC_COMMANDS)
        parser.error(f"argument command: invalid choice: {args.command!r} (choose from {choices})")
    return args


def main(argv=None):
    args = parse_args(argv or sys.argv[1:])
    requires_credentials = args.command in {"start", "run", "watch", "restart"}
    config = load_config(args.runtime_config, require_credentials=False)

    if requires_credentials and missing_credentials(config):
        if args.runtime_config:
            validate_config(config, require_credentials=True)
        print("First-time setup is needed before connecting.")
        init_config(config)
        config = load_config(args.runtime_config, require_credentials=True)

    if args.command == "init":
        return init_config(config)
    if args.command == "start":
        return start(config)
    if args.command == "run":
        return run(config)
    if args.command == "watch":
        return watch(config)
    if args.command == "stop":
        return stop(config)
    if args.command == "restart":
        return restart(config)
    if args.command == "status":
        return status(config)
    if args.command == "logs":
        return logs(config, args.lines)
    if args.command == "doctor":
        return doctor(config)
    if args.command == "test":
        return test_connection(config, args.test_url)
    return 2


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    raise SystemExit(main())
