# PKU VPN Connector

A single-file command for connecting to PKU VPN with `openconnect`, `ocproxy`, and `tmux`.

The shareable tool is `connect.sh`. It does not contain personal credentials. Each user stores their own private config in `~/.pku-vpn/config.json`.

## Requirements

Install the command-line dependencies:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

The script is intended for macOS PKU users with Python 3 available as `python3`.
If multiple Python installations exist, `connect.sh` prefers one that can import `pexpect`.

## Setup

This checkout lives at:

```text
~/code/pku-vpn-connector
```

Make the script executable:

```sh
chmod +x connect.sh
```

Optional: expose it from your home directory:

```sh
ln -s ~/code/pku-vpn-connector/connect.sh ~/connect.sh
```

Create your private local config:

```sh
./connect.sh init
```

You will be prompted for:

- PKU username
- PKU password
- ID-card last 6 digits
- phone middle 4 digits
- SOCKS proxy port, default `11080`

The config is written to `~/.pku-vpn/config.json` with user-only permissions.

## Usage

Start the VPN in the background:

```sh
./connect.sh
# or
./connect.sh start
```

Check connection status:

```sh
./connect.sh status
```

Show recent logs:

```sh
./connect.sh logs
./connect.sh logs -n 40
```

Restart the VPN:

```sh
./connect.sh restart
```

Stop the VPN:

```sh
./connect.sh stop
```

Run in the foreground for debugging:

```sh
./connect.sh run
```

The background connection uses tmux session `pku-vpn`. The SOCKS proxy listens on the configured port, usually `11080`.

## Configuration

Default config path:

```text
~/.pku-vpn/config.json
```

Logs:

```text
~/.pku-vpn/connect.log
```

Runtime config used by tmux:

```text
~/.pku-vpn/runtime.json
```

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
PKU_VPN_PYTHON
```

Precedence is: built-in defaults, then `~/.pku-vpn/config.json`, then environment variables.

Example temporary port override:

```sh
PKU_VPN_PROXY_PORT=11081 ./connect.sh restart
```

## Sharing

Share only `connect.sh` and this README, or share this `pku-vpn-connector` directory.

Do not share:

- `~/.pku-vpn/config.json`
- `~/.pku-vpn/runtime.json`
- `~/.pku-vpn/connect.log`

The script redacts credentials from logs, but logs can still contain IP addresses, session IDs, timestamps, and connection diagnostics.

## Troubleshooting

If dependencies are missing, the script prints install hints. The usual fix is:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

If the VPN does not connect:

```sh
./connect.sh status
./connect.sh logs -n 80
```

If the tmux session is stuck:

```sh
./connect.sh stop
./connect.sh start
```

If your credentials changed:

```sh
./connect.sh init
```

If your shell is unusual, these forms should all work:

```sh
./connect.sh status
bash connect.sh status
zsh connect.sh status
```
