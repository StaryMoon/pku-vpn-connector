# PKU VPN Connector

A single-file command for connecting to PKU VPN with `openconnect`, `ocproxy`, and `tmux`.

The shareable tool is `connect.py`. It does not contain personal credentials. Each user stores their own private config in a local `.pku-vpn/` folder beside `connect.py`.

## Requirements

Install the command-line dependencies:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

The script is intended for macOS PKU users with Python 3.6 or newer available as `python3`.

## Setup

Put `connect.py` in the folder where you want this tool to live, then make it executable:

```sh
chmod +x connect.py
```

Create your private local config:

```sh
./connect.py init
```

You will be prompted for:

- PKU username
- PKU password
- ID-card last 6 digits
- phone middle 4 digits
- SOCKS proxy port, default `11080`

The config is written to `.pku-vpn/config.json` beside `connect.py` with user-only permissions.

Before connecting, run:

```sh
./connect.py doctor
```

`doctor` checks dependencies, local config, permissions, and whether the SOCKS port is already in use. It does not connect to the VPN.

## Usage

Start the VPN in the background:

```sh
./connect.py
# or
./connect.py start
```

Check connection status:

```sh
./connect.py status
```

Test that the SOCKS proxy can reach PKU IT services:

```sh
./connect.py test
```

The default test target is `https://its.pku.edu.cn/`. If the VPN proxy is not running but the target is reachable directly, `test` reports that too. You can test another HTTP or HTTPS URL:

```sh
./connect.py test https://software.pku.edu.cn/
```

Show recent logs:

```sh
./connect.py logs
./connect.py logs -n 40
```

Restart the VPN:

```sh
./connect.py restart
```

Stop the VPN:

```sh
./connect.py stop
```

Run in the foreground for debugging:

```sh
./connect.py run
```

The background connection uses tmux session `pku-vpn`. The SOCKS proxy listens on the configured port, usually `11080`. If the VPN process exits after a connected session, the background session waits briefly and starts a new connection attempt.

## Configuration

Private files live beside `connect.py`:

```text
.pku-vpn/config.json
.pku-vpn/connect.log
.pku-vpn/runtime.json
```

`.gitignore` excludes `.pku-vpn/`, so local credentials and logs should not be committed when sharing this repository.

Supported environment overrides:

```sh
PKU_VPN_USER
PKU_VPN_PASS
PKU_VPN_ID_CARD
PKU_VPN_PHONE
PKU_VPN_PROXY_PORT
PKU_VPN_OPENCONNECT
PKU_VPN_OCPROXY
PKU_VPN_TMUX
PKU_VPN_URL
```

Precedence is: built-in defaults, then `.pku-vpn/config.json`, then environment variables.

Example temporary port override:

```sh
PKU_VPN_PROXY_PORT=11081 ./connect.py restart
```

Prefer `./connect.py init` for saved credentials. Environment variables such as `PKU_VPN_PASS` can be visible in shell history, process environments, or terminal logs.

## Sharing

Share `connect.py` and this README, or share the whole `pku-vpn-connector` folder.

Do not share:

- `.pku-vpn/config.json`
- `.pku-vpn/runtime.json`
- `.pku-vpn/connect.log`
- screenshots or terminal output that include your account details

The script redacts configured credentials from logs, but logs can still contain IP addresses, session IDs, timestamps, and connection diagnostics.

Before uploading or sending a copy, check:

```sh
git status --short
```

There should be no `.pku-vpn/` files listed.

## Troubleshooting

Run the diagnostic command first:

```sh
./connect.py doctor
```

`doctor` checks local dependencies, config, permissions, and port availability. It does not connect to the VPN.

To test an active connection:

```sh
./connect.py test
```

If you are already on a campus network, `test` may report that the target is reachable directly without the VPN proxy.

If dependencies are missing, the usual fix is:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

If Homebrew is missing, install it from <https://brew.sh/>, then rerun the commands above.

If the VPN does not connect:

```sh
./connect.py status
./connect.py logs -n 80
```

If the tunnel drops after it was connected, background mode should restart it automatically. Use `./connect.py logs -n 120` to confirm whether the connector logged `connector watch restarting`. If the current tmux session was started with an older copy of the script, run:

```sh
./connect.py restart
```

If the SOCKS port is already in use, choose another port:

```sh
PKU_VPN_PROXY_PORT=11081 ./connect.py restart
```

If the tmux session is stuck:

```sh
./connect.py stop
./connect.py start
```

If your PKU password or verification details changed:

```sh
./connect.py init
```

You can also run the script through Python directly:

```sh
python3 connect.py status
```
