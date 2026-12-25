# BTC15 Clean V1

Independent forward paper simulator for KXBTC15M on the existing EC2 host.
Python 3.9+ with system timezone data, SQLite and the standard library.
No account credentials, order submission, real balance or changes to the other workers.

## Install on Amazon Linux 2023

Use a GitHub identity with read access to this private repository.
The leading hyphen in the repository name is intentional.

```bash
cd "$HOME"
git clone git@github-btc15:AbdelElmadani/-BTC15-Clean-V1.git btc15-clean-v1
cd btc15-clean-v1
bash install.sh
```

The installer runs offline tests, then checks the shared quote, price, signal and
public market feeds before installing the separate user unit. It restarts only
btc15-clean.service. Run during a healthy active market. The first partial market
is skipped. For a new main revision run git pull --ff-only and bash install.sh.

The shared quote publisher and both local data hubs must keep running.
The service reads these sources in read-only mode.

- ~/btc15-market-calm-shadow/market-calm.sqlite3 for market_targets, raw_prices and diagnostic decisions
- ~/btc15-coinbase-shadow/coinbase-hub-v1.sqlite3 for PREVENT signals
- The version 1 JSON quote file discovered from the existing worker's --quote-cache argument

If discovery fails, put a single line CLEAN_QUOTE_CACHE=/absolute/path/to/quote.json
in ~/.config/btc15-clean.env and rerun the installer. Supply only the quote path.
Public Kalshi GETs read the opposite top bid once per review and fetch the final
market result for reviewed tickers. Settlement retries unresolved results every
two minutes or longer. There is no base quote polling over HTTP.
See [public market data](https://docs.kalshi.com/getting_started/making_your_first_request)
and [order books](https://docs.kalshi.com/api-reference/market/get-market-orderbook).

## Operations

```bash
cd ~/btc15-clean-v1
systemctl --user is-active btc15-clean.service
journalctl --user -u btc15-clean.service -n 20 --no-pager -o cat
python3 -B clean.py report
python3 -B compare.py
python3 -B clean.py report --csv "$HOME/clean-$(date +%s).csv"
systemctl --user stop btc15-clean.service
```

Run the stop command only to pause collection. Raw observations are private in
~/btc15-clean-state/study.sqlite3 outside the checkout. Each ticker is claimed
once. An interrupted review is marked incomplete and never retried. No deletion
or automatic upload. Monitor disk use with du -sh ~/btc15-clean-state.
Export uses a fresh filename. Report columns are gross USD with fractional
contracts on a fixed $100 stake and no fees, slippage or guaranteed fills.

## Decision path

1. Sample the shared feed about twice a second. Use the sign of spot minus target.
   Divide absolute distance by the square root of seconds left. From 0 through
   145 seconds require 5, through 200 require 8, through 210 require 11, through
   450 require 12. Require over 15 seconds at review and ask in [0.50, 1).
2. Wait five seconds. Even if a warning fired, capture the opposite top bid
   for the counterfactual. Require fresh matching active quote, sufficient depth,
   unchanged side, qualifying score, more than ten seconds left, and a check
   within 6.25 seconds. Use raw BRTI timestamps for Orange. Keep a 1.5s edge
   tolerance and 2.01s maximum internal gap. Fail closed for missing inputs.
3. PREVENT needs valid signal coverage, at least eight observations per second
   and no gaps above 350ms. An adverse warning requires $5 move and $10 lead.
4. V5 checks the 360 seconds ending at the final decision across all routes.
   Any sample within the inclusive band on either side blocks. Dynamic uses
   the latest absolute distance D to set one band for the entire window.
   The rate is 20% up to $40, linear to 50% at $140, then 50%.
   Round D times the rate half-up to cents and clamp to $20–$100.
   Fixed uses ±$20. Incomplete history blocks both.
5. Wait for an official finalized yes/no outcome. Pending stays separate.

## Experiments

v5_dynamic uses neither Market Calm nor Loss Brake as vetoes. v5_fixed changes
only Orange. no_orange omits Orange. with_calm requires GREEN twice.
with_edge and with_reversal test each brake. with_brake tests both.
both_controls adds Calm and both brakes. without_warning still needs valid
coverage and the five-second recheck. All variants except v5_fixed use Dynamic
unless Orange is explicitly omitted.

Every plan shares one first candidate and one book snapshot. A veto cannot
move a variant to a later opportunity. These are paired comparisons, not exact
reconstructions of independent workers. A common failure takes precedence in
the reason column. Inspect the event JSON for other recorded flags. No review
can mean no opportunity or feed outage. Compare.py excludes these markets,
unknown decisions, unfinished sessions and startup gaps. It compares against
the existing $100 paper ledger on common tickers, including different sides
and timing, so differences are descriptive.

The managed_v5_dynamic row simulates waiting for settlement, stopping after the first
loss and pausing after a gross return of at least 6% until the next 23:00 New York.
It uses observation time of settlement. The collector continues for research.
This is independent of the real worker's net-of-fees controls.

Change strategy.py to add one plan to PLANS and decide, then add tests.
Changes to strategy.py, sources.py or clean.py automatically split cohorts by
source hash. Keep previous plan keys for old reports. Compare only paired rows
within a version. For a separately named study use clean.py run --experiment NAME
instead of the service while it is stopped. Never run two collectors.
Use fresh unseen markets to validate changes and include losses, drawdown,
pending results and coverage in every review.

## Optional Telegram alerts

Run `bash install-alerts.sh` after the collector is installed. The separate
btc15-clean-alerts.service reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from
~/btc15-smart-bot/.env (literal values), respects TELEGRAM_ENABLED=false and
only calls sendMessage. No polling of Telegram commands. The collector continues
unchanged. Disable with `systemctl --user disable --now btc15-clean-alerts.service`.

Every message begins with "clean b1". First activation sends one confirmation.
New paper buys across the nine plans share one entry and one final per market.
Only participating plans count. Unknown data or interrupted reviews can alert.
Ordinary skips are silent. Daily figures at 00:10 New York use the previous
close date, starting at activation, grouped by experiment and version.
Late results appear as pending in that snapshot. Gross results exclude fees.
The read-only study connection and private alerts.sqlite3 queue are separate.
Delivery retries after errors. An ambiguous Telegram timeout can duplicate a send.


## Upgrade to forward-02

Restart both Clean units together after updating. The current partial market
may be skipped. No database migration is needed. Historical rows retain
their original plan names and version. V2 and V4C no longer run.
The first two stored plans are the baseline and the Orange alternative.
Compare only within the same experiment and version.
