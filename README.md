# Clickstream Cleaning Pipeline

A Python script that cleans a large website clickstream file without loading it all into memory. It works in two phases: first it cleans the file chunk by chunk and sorts the rows into buckets by visitor, then it processes one bucket at a time to remove the problems that need a visitor's whole history, and builds sessions.

## Files
- `make_clickstream.py`: creates a sample clickstream (`clickstream.csv`) full of realistic problems, and `truth.json` with the correct answers
- `clickstream_cleaning.py`: the cleaning pipeline

## How it works

**Phase 1, chunk by chunk (10,000 rows at a time)**
1. Remove unreadable or impossible timestamps (outside the analysis window)
2. Standardize event type spellings (`PageView`, `view`, and `page_view` become `page_view`) and remove unknown types
3. Define the visitor: the user ID, or the anonymous ID when there isn't one
4. Remove internal test accounts and self-declared bots (by user agent)
5. Remove exact duplicate events by event ID, both within a chunk and across chunks (by remembering the IDs already seen)
6. Normalize URLs: lower case, no domain, no fragment, no tracking tags (`utm_*`, `fbclid`, `gclid`), no trailing slash
7. Write each row into one of 4 bucket files by hashing the visitor, so all of a visitor's events end up together

**Phase 2, one bucket at a time**
1. Remove near-duplicates: the same visitor, event, and page less than 2 seconds after the previous one (double clicks)
2. Remove robots that look human: visitors with more than 20 events inside one minute
3. Build sessions: a new session starts after 30 minutes of silence
4. Summarize each session (events, page views, carts, purchases, duration)

**Check:** compare the results with `truth.json`, which the generator wrote.

## Example results (sample data)

25,621 raw rows are read in 3 chunks.

| Step | Rows |
|------|------|
| Unreadable or impossible timestamps | 210 |
| Unknown event types | 210 |
| Internal test accounts | 240 |
| Bots by user agent | 1,136 |
| Duplicates inside a chunk | 377 |
| Duplicates across chunks | 255 |
| Near-duplicates (double clicks) | 636 |
| Robots with normal user agents (8 visitors) | 1,474 |
| **Kept** | **21,083 (82.3%)** |

| Result vs truth | Pipeline | Truth |
|-----------------|----------|-------|
| Events | 21,083 | 21,083 |
| Sessions | 2,599 | 2,599 |
| Visitors | 1,200 | 1,200 |

- 12 distinct page URLs after normalizing (10 pages and 2 searches), down from many spellings
- 8.1 events per session (median 8), median session length 7.0 minutes, 7% of sessions with a purchase
- Reading repeated text as categories cut one chunk's memory from 5.1 MB to 3.1 MB

## How to run
```bash
python make_clickstream.py
python clickstream_cleaning.py
```
This creates `clickstream.csv`, `truth.json`, `clean_events.csv`, and `clean_sessions.csv` in the same folder.

## What I learned
- Processing a big file in chunks, and tracking what each cleaning step removed in an audit dictionary
- Reading repeated text columns as `category` to save memory
- Removing duplicates across chunks by remembering IDs already seen
- Normalizing URLs with a chain of regular expressions
- Why some cleaning needs a visitor's whole history, and how bucketing by `hash(visitor) % 4` makes that possible without loading everything
- Spotting near-duplicates with `groupby().diff()` and robots with per-minute counts
- Building sessions with a 30-minute gap rule and `cumsum()`
- Checking a pipeline against planted ground truth

## Limitations
- **Simulated data.** The pipeline matches the truth exactly here partly because the generator and the rules were designed together. Real data is messier.
- Timestamps must all be in one ISO-style format. A valid timestamp in another format is counted as a bad one and dropped.
- A visitor who browses anonymously and later logs in is counted as two visitors.
- Bots are found by a substring match on the user agent, which can flag ordinary browsers.
- Duplicate detection keeps every event ID in memory, which is fine here but won't scale to billions of events.
- The analysis window (2024-01-01 to 2024-03-08) is hard-coded, and events outside it are removed.
- Event types such as `scroll` and `heartbeat` are removed as unknown.
- The thresholds (2 seconds, 20 events a minute, 30 minutes) are common defaults, not tuned.

## Dependencies
Requires NumPy and pandas:
```bash
pip install numpy pandas
```
