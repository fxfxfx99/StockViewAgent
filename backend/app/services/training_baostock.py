"""Single-page BaoStock adapter, isolated from interactive K-line requests."""
from datetime import date
import json
import sys

from app.services import kline_baostock, kline_replay


def fetch(symbol, interval, start, end):
    if interval == "1d":
        return kline_replay._baostock_history(symbol, date.fromisoformat(start), date.fromisoformat(end))["candles"]
    bs = kline_baostock._ensure_baostock()
    rows = kline_baostock._query_all(bs.query_history_k_data_plus(
        kline_baostock._yahoo_to_bs_code(symbol), "date,time,open,high,low,close,volume,amount",
        start_date=start, end_date=end, frequency="5", adjustflag="3"))
    return kline_baostock._rows_to_minute_candles(rows)


if __name__ == "__main__":
    # Keep SDK login and atexit logout messages out of the JSON channel.
    output, sys.stdout = sys.stdout, sys.stderr
    json.dump(fetch(*sys.argv[1:]), output, allow_nan=False, separators=(",", ":"))
