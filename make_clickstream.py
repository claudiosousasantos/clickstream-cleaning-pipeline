import json
import os
import numpy as np
import pandas as pd

rs = np.random.RandomState(2)

normal_agents = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_3) Safari/605.1",
    "Mozilla/5.0 (Linux; Android 14) Chrome/122.0 Mobile",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_3) Firefox/123.0",
]
bot_agents = ["Googlebot/2.1 (+http://www.google.com/bot.html)", "python-requests/2.31.0", "curl/8.4.0"]
countries = ["BR", "US", "DE", "JP"]
spellings = {
    "page_view": ["page_view", "pageview", "Page_View", "PAGE_VIEW", "view"],
    "click": ["click", "Click"],
    "add_to_cart": ["add_to_cart", "addToCart", "Add_To_Cart"],
    "purchase": ["purchase", "Purchase"],
}
day0 = pd.Timestamp("2024-03-04", tz="UTC")


def make_url():
    kind = rs.choice(["home", "movie", "series", "search", "cart", "checkout"], p=[0.2, 0.35, 0.2, 0.15, 0.06, 0.04])
    if kind == "home":
        path = "/home"
    elif kind == "movie":
        path = "/movies/%d" % rs.randint(1, 60)
    elif kind == "series":
        path = "/series/%d" % rs.randint(1, 30)
    elif kind == "search":
        path = "/search?q=" + rs.choice(["space", "love", "crime", "comedy"])
    elif kind == "cart":
        path = "/cart"
    else:
        path = "/checkout"
    if rs.rand() < 0.15:
        path = path.title().replace("?Q=", "?q=")
    if rs.rand() < 0.20 and "?" not in path:
        path = path + "/"
    if rs.rand() < 0.30:
        tracking = "utm_source=ad&utm_medium=cpc" if rs.rand() < 0.5 else "fbclid=ab12cd"
        path = path + ("&" if "?" in path else "?") + tracking
    if rs.rand() < 0.10:
        path = path + "#top"
    host = rs.choice(["https://www.example.com", "http://example.com", "https://m.example.com"])
    return host + path


rows = []
visitors = []
for n in range(1, 301):
    visitors.append(("u%04d" % n, "a-%05d" % n))                  # logged-in users
for n in range(1, 201):
    visitors.append((None, "a-%05d" % (10000 + n)))              # anonymous visitors

# Real visitors: a few sessions each, at least 76 minutes apart
for user_id, anon_id in visitors:
    agent = normal_agents[rs.randint(0, len(normal_agents))]
    country = countries[rs.randint(0, len(countries))]
    n_sessions = rs.randint(1, 6)
    slots = rs.choice(36, size=n_sessions, replace=False)
    for slot in slots:
        start = day0 + pd.Timedelta(hours=2 * int(slot), minutes=int(rs.randint(0, 21)))
        t = start
        for i in range(rs.randint(2, 13)):
            if i > 0:
                t = t + pd.Timedelta(seconds=float(rs.randint(5, 121)) + rs.randint(0, 1000) / 1000)
            kind = rs.choice(["page_view", "click", "add_to_cart", "purchase"], p=[0.62, 0.22, 0.12, 0.04])
            rows.append({"true_time": t, "user_id": user_id, "anon_id": anon_id, "event_type": rs.choice(spellings[kind]),
                         "url": make_url(), "user_agent": agent, "country": country, "kind": kind,
                         "session_key": (user_id or anon_id, int(slot)), "real": True})

# Three robots that announce themselves
for k in range(3):
    t = day0 + pd.Timedelta(hours=3)
    for i in range(10000):
        t = t + pd.Timedelta(seconds=float(rs.uniform(0.5, 20)))
        rows.append({"true_time": t, "user_id": None, "anon_id": "bot-%d" % k, "event_type": "page_view",
                     "url": make_url(), "user_agent": bot_agents[k], "country": "US", "kind": "page_view",
                     "session_key": None, "real": False})

# One robot that pretends to be a person
t = day0 + pd.Timedelta(days=1, hours=14)
for i in range(1500):
    t = t + pd.Timedelta(seconds=float(rs.uniform(1.5, 3.0)))
    rows.append({"true_time": t, "user_id": None, "anon_id": "a-99999", "event_type": "page_view",
                 "url": "https://www.example.com/movies/%d" % rs.randint(1, 60), "user_agent": normal_agents[0],
                 "country": "DE", "kind": "page_view", "session_key": None, "real": False})

# Internal test accounts
for name in ["test_001", "test_002"]:
    t = day0 + pd.Timedelta(days=2, hours=9)
    for i in range(60):
        t = t + pd.Timedelta(seconds=float(rs.randint(5, 60)))
        rows.append({"true_time": t, "user_id": name, "anon_id": "a-" + name, "event_type": "page_view",
                     "url": make_url(), "user_agent": normal_agents[0], "country": "BR", "kind": "page_view",
                     "session_key": None, "real": False})

events = pd.DataFrame(rows).sort_values("true_time").reset_index(drop=True)
events["event_id"] = ["ev-%07d" % i for i in range(1, len(events) + 1)]
events["ts"] = events["true_time"].dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]

# Near-duplicates (double fires) of 2% of real page views
real_pv = events[(events["real"]) & (events["kind"] == "page_view")]
twin_src = real_pv.sample(frac=0.02, random_state=1)
twins = twin_src.copy()
twins["true_time"] = twins["true_time"] + pd.to_timedelta(rs.randint(200, 900, size=len(twins)), unit="ms")
twins["ts"] = twins["true_time"].dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
twins["event_id"] = ["tw-%05d" % i for i in range(len(twins))]
twins["real"] = False

# Corrupt the timestamp of some real events
candidates = events[(events["real"]) & (~events.index.isin(twin_src.index))]
corrupt_idx = candidates.sample(frac=0.007, random_state=2).index
kinds = rs.choice(["epoch", "future", "garbage"], size=len(corrupt_idx), p=[0.3, 0.3, 0.4])
for idx, k in zip(corrupt_idx, kinds):
    events.loc[idx, "ts"] = {"epoch": "1970-01-01 00:00:00.000", "future": "2099-01-01 00:00:00.000",
                             "garbage": "not-a-date"}[k]
events["valid_ts"] = True
events.loc[corrupt_idx, "valid_ts"] = False

all_events = pd.concat([events, twins], ignore_index=True).sort_values("true_time").reset_index(drop=True)

# Exact duplicates, delivered much later in the file
dup_src = all_events[all_events["valid_ts"].fillna(True)].sample(frac=0.03, random_state=3)
dups = dup_src.copy()
dups["order_key"] = dups.index + rs.randint(5000, 20000, size=len(dups))
all_events["order_key"] = all_events.index.astype(float)
final = pd.concat([all_events, dups], ignore_index=True).sort_values("order_key").reset_index(drop=True)

# The answer key
real_valid = all_events[(all_events["real"]) & (all_events["valid_ts"].fillna(True))]
truth = {
    "true_events": int(len(real_valid)),
    "true_sessions": int(real_valid["session_key"].nunique()),
    "true_visitors": int(real_valid["anon_id"].nunique()),
}
json.dump(truth, open("truth.json", "w"))

cols = ["event_id", "ts", "user_id", "anon_id", "event_type", "url", "user_agent", "country"]
final[cols].to_csv("clickstream.csv", index=False)

print(len(final), truth)
print(os.path.getsize("clickstream.csv") / 1e6, "MB")