# PKU VPN Connector

A single-file command for connecting to PKU VPN with `openconnect`, `ocproxy`, and `tmux`.

This is an unofficial helper intended for PKU students. It does not bypass PKU account rules or provide access to anyone without valid PKU VPN credentials.

The shareable tool is `connect.sh`. It does not contain personal credentials. Each user stores their own private config in a local `.pku-vpn/` folder beside `connect.sh`.

## Requirements

Install the command-line dependencies:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

The script is intended for macOS PKU users with Python 3.6 or newer available as `python3`.
If multiple Python installations exist, `connect.sh` prefers one that can import `pexpect`.

## Setup

Put `connect.sh` in the folder where you want this tool to live, then make it executable:

```sh
chmod +x connect.sh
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

The config is written to `.pku-vpn/config.json` beside `connect.sh` with user-only permissions.

Before connecting, run:

```sh
./connect.sh doctor
```

`doctor` checks dependencies, local config, permissions, and whether the SOCKS port is already in use. It does not connect to the VPN.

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

Private files live beside `connect.sh`:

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
PKU_VPN_PYTHON
```

Precedence is: built-in defaults, then `.pku-vpn/config.json`, then environment variables.

Example temporary port override:

```sh
PKU_VPN_PROXY_PORT=11081 ./connect.sh restart
```

Prefer `./connect.sh init` for saved credentials. Environment variables such as `PKU_VPN_PASS` can be visible in shell history, process environments, or terminal logs.

## Sharing

Share `connect.sh` and this README, or share the whole `pku-vpn-connector` folder.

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
./connect.sh doctor
```

If dependencies are missing, the usual fix is:

```sh
brew install openconnect ocproxy tmux
python3 -m pip install --user pexpect
```

If Homebrew is missing, install it from <https://brew.sh/>, then rerun the commands above.

If the VPN does not connect:

```sh
./connect.sh status
./connect.sh logs -n 80
```

If the SOCKS port is already in use, choose another port:

```sh
PKU_VPN_PROXY_PORT=11081 ./connect.sh restart
```

If the tmux session is stuck:

```sh
./connect.sh stop
./connect.sh start
```

If your PKU password or verification details changed:

```sh
./connect.sh init
```

If your shell is unusual, these forms should all work:

```sh
./connect.sh status
bash connect.sh status
zsh connect.sh status
```
