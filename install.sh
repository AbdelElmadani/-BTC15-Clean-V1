#!/bin/bash
set -eu
cd "$HOME/btc15-clean-v1"
if [ -f "$HOME/.config/btc15-clean.env" ]; then
    export CLEAN_QUOTE_CACHE="$(sed -n 's/^CLEAN_QUOTE_CACHE=//p' "$HOME/.config/btc15-clean.env")"
fi
/usr/bin/python3 -B -m unittest -q
/usr/bin/python3 -B clean.py doctor
mkdir -p "$HOME/.config/systemd/user"
install -m 644 btc15-clean.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable btc15-clean.service
systemctl --user restart btc15-clean.service
sleep 2
systemctl --user is-active btc15-clean.service
journalctl --user -u btc15-clean.service -n 5 --no-pager -o cat
