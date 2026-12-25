#!/bin/bash
set -euo pipefail
cd "$HOME/btc15-clean-v1"
/usr/bin/python3 -B -m unittest -q test_alerts 2>&1 | tail -4
/usr/bin/python3 -B alerts.py check
install -m 644 btc15-clean-alerts.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable btc15-clean-alerts.service
systemctl --user restart btc15-clean-alerts.service
sleep 4
systemctl --user is-active btc15-clean-alerts.service
journalctl --user -u btc15-clean-alerts.service -n 6 --no-pager -o cat
