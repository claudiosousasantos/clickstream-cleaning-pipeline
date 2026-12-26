import glob
import json
import os

import pandas as pd

FILE = "clickstream.csv"
CHUNK_ROWS = 10000
N_BUCKETS = 4
EARLIEST = pd.Timestamp("2024-01-01", tz="UTC")
LATEST = pd.Timestamp("2024-03-08", tz="UTC")

type_map = {"pageview": "page_view", "view": "page_view", "click": "click",
            "addtocart": "add_to_cart", "purchase": "purchase"}
bot_pattern = r"bot|crawler|spider|python-requests|curl|headless"

# ---------- 0. Memory: read repeated text as categories ----------
raw = pd.read_csv(FILE, nrows=CHUNK_ROWS, dtype=str)
slim = pd.read_csv(FILE, nrows=CHUNK_ROWS, dtype={"event_id": str, "ts": str, "user_id": str, "anon_id": str,
                   "event_type": "category", "url": str, "user_agent": "category", "country": "category"})
print(f"One chunk in memory: {raw.memory_usage(deep=True).sum() / 1e6:.1f} MB as text, "
      f"{slim.memory_usage(deep=True).sum() / 1e6:.1f} MB with categories")

# ---------- 1. Phase 1: clean each chunk, then split rows into buckets by visitor ----------
for old_file in glob.glob("bucket_*.csv") + glob.glob("clean_events.csv"):
    os.remove(old_file)

audit = {"rows_in": 0, "bad_time": 0, "bad_type": 0, "test_users": 0, "bot_agents": 0,
         "duplicate_in_chunk": 0, "duplicate_across_chunks": 0, "to_phase2": 0}
seen_ids = set()
chunks = 0

for chunk in pd.read_csv(FILE, chunksize=CHUNK_ROWS, dtype=str):
    chunks += 1
    audit["rows_in"] += len(chunk)

    # impossible or unreadable timestamps
    chunk["time"] = pd.to_datetime(chunk["ts"], errors="coerce", utc=True)
    bad_time = chunk["time"].isnull() | (chunk["time"] < EARLIEST) | (chunk["time"] > LATEST)
    audit["bad_time"] += int(bad_time.sum())
    chunk = chunk[~bad_time]

    # one spelling per event type
    type_key = chunk["event_type"].str.lower().str.replace(r"[^a-z]", "", regex=True)
    chunk["event_type"] = type_key.map(type_map)
    bad_type = chunk["event_type"].isnull()
    audit["bad_type"] += int(bad_type.sum())
    chunk = chunk[~bad_type]

    # who is the visitor?
    chunk["visitor"] = chunk["user_id"].fillna(chunk["anon_id"])

    # internal test accounts
    is_test = chunk["user_id"].str.startswith("test_", na=False)
    audit["test_users"] += int(is_test.sum())
    chunk = chunk[~is_test]

    # self-declared bots
    is_bot = chunk["user_agent"].str.contains(bot_pattern, case=False, regex=True, na=False)
    audit["bot_agents"] += int(is_bot.sum())
    chunk = chunk[~is_bot]

    # exact duplicates, inside the chunk and across chunks
    before = len(chunk)
    chunk = chunk.drop_duplicates(subset="event_id")
    audit["duplicate_in_chunk"] += before - len(chunk)

    already_seen = chunk["event_id"].isin(seen_ids)
    audit["duplicate_across_chunks"] += int(already_seen.sum())
    chunk = chunk[~already_seen]
    seen_ids.update(chunk["event_id"])

    # normalize URLs
    url = chunk["url"].str.lower()
    url = url.str.replace(r"^https?://[^/]+", "", regex=True)
    url = url.str.replace(r"#.*$", "", regex=True)
    url = url.str.replace(r"([?&])(utm_[a-z]+|fbclid|gclid)=[^&]*", r"\1", regex=True)
    url = url.str.replace(r"\?&+", "?", regex=True)
    url = url.str.replace(r"&&+", "&", regex=True)
    url = url.str.replace(r"[?&]+$", "", regex=True)
    url = url.str.replace(r"/+(?=\?|$)", "", regex=True)
    chunk["url"] = url.replace("", "/")

    chunk = chunk[["event_id", "time", "visitor", "event_type", "url", "country"]]
    audit["to_phase2"] += len(chunk)

    # send every visitor's events to the same bucket file
    bucket = pd.util.hash_pandas_object(chunk["visitor"], index=False) % N_BUCKETS
    for b in range(N_BUCKETS):
        part = chunk[(bucket == b).values]
        path = f"bucket_{b}.csv"
        part.to_csv(path, mode="a", header=not os.path.exists(path), index=False)

print(f"\nPHASE 1 ({chunks} chunks)")
for key, value in audit.items():
    print(f"  {key:<24} {value:>7,}")

# ---------- 2. Phase 2: one bucket at a time ----------
session_tables = []
phase2 = {"near_duplicates": 0, "rate_bot_events": 0, "rate_bot_visitors": 0, "final_events": 0}
unique_urls = set()

for b in range(N_BUCKETS):
    df = pd.read_csv(f"bucket_{b}.csv")
    df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")

    # near-duplicates: same visitor, event, and page less than 2 seconds after the previous one
    df = df.sort_values(["visitor", "event_type", "url", "time"])
    gap = df.groupby(["visitor", "event_type", "url"])["time"].diff().dt.total_seconds()
    near_duplicate = gap < 2
    phase2["near_duplicates"] += int(near_duplicate.sum())
    df = df[~near_duplicate]

    # robots that look human: more than 20 events inside one minute
    minute = df["time"].dt.floor("min")
    per_minute = df.groupby(["visitor", minute]).size()
    peak = per_minute.groupby(level=0).max()
    bot_visitors = peak[peak > 20].index

    is_rate_bot = df["visitor"].isin(bot_visitors)
    phase2["rate_bot_events"] += int(is_rate_bot.sum())
    phase2["rate_bot_visitors"] += len(bot_visitors)
    df = df[~is_rate_bot]

    # sessions: a new session starts after 30 minutes of silence
    df = df.sort_values(["visitor", "time"]).reset_index(drop=True)
    gap = df.groupby("visitor")["time"].diff()
    new_session = gap.isnull() | (gap > pd.Timedelta(minutes=30))
    df["session_no"] = new_session.groupby(df["visitor"]).cumsum()
    df["session_id"] = df["visitor"] + "-" + df["session_no"].astype(str)

    df["is_view"] = df["event_type"] == "page_view"
    df["is_cart"] = df["event_type"] == "add_to_cart"
    df["is_buy"] = df["event_type"] == "purchase"

    sessions_here = df.groupby("session_id").agg(
        visitor=("visitor", "first"),
        start=("time", "min"),
        end=("time", "max"),
        events=("event_id", "count"),
        page_views=("is_view", "sum"),
        carts=("is_cart", "sum"),
        purchases=("is_buy", "sum"),
    )
    session_tables.append(sessions_here)

    phase2["final_events"] += len(df)
    unique_urls.update(df["url"].unique())

    clean_cols = ["event_id", "time", "visitor", "session_id", "event_type", "url", "country"]
    df[clean_cols].to_csv("clean_events.csv", mode="a", header=not os.path.exists("clean_events.csv"), index=False)

print("\nPHASE 2")
for key, value in phase2.items():
    print(f"  {key:<24} {value:>7,}")

# ---------- 3. Results and a check against the planted truth ----------
sessions = pd.concat(session_tables)
sessions["duration_sec"] = (sessions["end"] - sessions["start"]).dt.total_seconds()
sessions.to_csv("clean_sessions.csv")

truth = json.load(open("truth.json"))

print("\nRESULT vs TRUTH (we only know the truth because we generated the data)")
print(f"  events    {phase2['final_events']:>6,}  vs {truth['true_events']:>6,}")
print(f"  sessions  {len(sessions):>6,}  vs {truth['true_sessions']:>6,}")
print(f"  visitors  {sessions['visitor'].nunique():>6,}  vs {truth['true_visitors']:>6,}")
print(f"  distinct page URLs after normalizing: {len(unique_urls)}")

print("\nSESSION SUMMARY")
print(f"  events per session: {sessions['events'].mean():.1f} (median {sessions['events'].median():.0f})")
print(f"  median session length: {sessions['duration_sec'].median() / 60:.1f} minutes")
print(f"  sessions with a purchase: {(sessions['purchases'] > 0).mean() * 100:.0f}%")

removed = audit["rows_in"] - phase2["final_events"]
print(f"\nKept {phase2['final_events']:,} of {audit['rows_in']:,} rows "
      f"({phase2['final_events'] / audit['rows_in'] * 100:.1f}%); removed {removed:,}")
print(f"Bots identified by user agent alone: {audit['bot_agents'] / audit['rows_in'] * 100:.0f}% of the raw rows")

for path in glob.glob("bucket_*.csv"):
    os.remove(path)