import os, time, random, threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
from tvDatafeed import TvDatafeed, Interval

# ===== SETTINGS =====
SYMBOLS_FILE = 'symbols.txt'
EXCHANGE     = 'NSE'
MAX_WORKERS  = 3
MAX_RETRIES  = 3
FETCH_ROUNDS = 3
N_BARS       = 500                  # monthly bars (poori history)
CSV_PATH     = 'output/monthly_levels.csv'

MERGE_PCT    = 0.5                  # itne % ke andar wale levels merge
RANGE_PCT    = None                 # None = saare levels, 6.0 = Pine chart jaisa
HIDE_BROKEN  = False
MAX_STORE    = 300

TV_SYMBOL_MAP = {'BAJAJ-AUTO': 'BAJAJ_AUTO', 'M&M': 'M_M'}
COLUMNS = ['symbol', 'cmp', 'type', 'level', 'count', 'since', 'dist_pct', 'label']

def load_symbols(path=SYMBOLS_FILE):
    if not os.path.exists(path):
        raise SystemExit(f"{path} nahi mila")
    with open(path, encoding='utf-8') as f:
        raw = f.read().replace(',', '\n')
    seen, out = set(), []
    for line in raw.splitlines():
        s = line.strip().upper()
        if s and not s.startswith('#') and s not in seen:
            seen.add(s)
            out.append(s)
    if not out:
        raise SystemExit(f"{path} khaali hai")
    return out

_local = threading.local()

def get_tv():
    if getattr(_local, 'tv', None) is None:
        _local.tv = TvDatafeed()
    return _local.tv

def fetch_symbol(sym):
    for _ in range(MAX_RETRIES):
        try:
            df = get_tv().get_hist(symbol=TV_SYMBOL_MAP.get(sym, sym), exchange=EXCHANGE,
                                   interval=Interval.in_monthly, n_bars=N_BARS)
            if df is not None and not df.empty:
                return sym, df
            _local.tv = None
        except Exception:
            _local.tv = None
        time.sleep(random.uniform(3, 6))
    return sym, None

def fetch_all(symbols):
    data, missing = {}, list(symbols)
    for rnd in range(1, FETCH_ROUNDS + 1):
        if not missing:
            break
        failed = []
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            for f in as_completed([ex.submit(fetch_symbol, s) for s in missing]):
                s, df = f.result()
                if df is not None:
                    data[s] = df
                else:
                    failed.append(s)
        missing = failed
        print(f"Round {rnd}: mila {len(data)}, baaki {len(missing)}")
        if missing:
            time.sleep(10)
    return data, missing

def raw_levels(df):
    """Pine f_levels(): last (running) candle use nahi hota. type 1 = R, -1 = S"""
    closes, dates = df['close'].tolist(), df.index
    levels, last_dir, last_change = [], 0, None
    for j in range(1, len(closes) - 1):
        c, pc = closes[j], closes[j - 1]
        if HIDE_BROKEN:
            levels = [l for l in levels
                      if not ((l[2] == 1 and c > l[0]) or (l[2] == -1 and c < l[0]))]
        d = 1 if c > pc else -1 if c < pc else 0
        if d:
            if last_dir and d != last_dir:
                levels.append((pc, last_change, last_dir))
                levels = levels[-MAX_STORE:]
            last_dir, last_change = d, dates[j]
    return levels

def merge_levels(levels, cmp_):
    """Pine f_draw(): range filter, sort, MERGE_PCT ke andar average"""
    if RANGE_PCT is not None:
        levels = [l for l in levels if abs(l[0] - cmp_) / cmp_ * 100 <= RANGE_PCT]
    levels = sorted(levels, key=lambda l: l[0])
    out, start = [], 0
    while start < len(levels):
        first, stop = levels[start][0], start
        while stop < len(levels) and (levels[stop][0] - first) / first * 100 <= MERGE_PCT:
            stop += 1
        group = levels[start:stop]
        count = len(group)
        level = sum(l[0] for l in group) / count
        kind = 'M' if count > 1 else 'R' if group[0][2] == 1 else 'S'
        out.append((level, kind, count, min(l[1] for l in group)))
        start = stop
    return out

def scan(data, symbols):
    rows = []
    for sym in symbols:
        df = data.get(sym)
        if df is None:
            continue
        cmp_ = float(df.iloc[-1]['close'])
        for level, kind, count, since in merge_levels(raw_levels(df), cmp_):
            label = f"Mn {kind} {level:.2f}" + (f" ({count})" if count > 1 else "")
            rows.append({'symbol': sym, 'cmp': round(cmp_, 2), 'type': kind,
                         'level': round(level, 2), 'count': count,
                         'since': since.strftime('%b-%Y'),
                         'dist_pct': round((level - cmp_) / cmp_ * 100, 2),
                         'label': label})
    return rows

def main():
    symbols = load_symbols()
    print(f"Symbols loaded: {len(symbols)} ({SYMBOLS_FILE})")
    data, failed = fetch_all(symbols)
    if failed:
        print(f"Failed ({len(failed)}):", failed)
    df = pd.DataFrame(scan(data, symbols)).reindex(columns=COLUMNS)
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    df.to_csv(CSV_PATH, index=False)
    print(f"CSV saved: {CSV_PATH} ({len(df)} levels, {df['symbol'].nunique()} symbols)")

if __name__ == "__main__":
    main()
