# Persistent Key-Value Store
Shayan Karki | EUID: sk3721

Python 3.10+; no runtime dependencies. Run `python kvstore.py` from the project directory (or `py -3 kvstore.py` on Windows). Commands are read from stdin; output is written to stdout with no prompts. Use EXIT or EOF to close. Quote values containing spaces.

## Protocol
| Command | Output |
|---|---|
| SET key value / MSET k v ... | OK |
| GET key | value or (nil) |
| DEL key / EXISTS key | 1 or 0 |
| MGET k1 k2 ... | space-separated values, missing values (nil) |
| EXPIRE key seconds | 1 or 0 |
| TTL key | seconds remaining, -1 without expiration, -2 missing |
| RANGE start end | space-separated sorted live keys, inclusive |
| BEGIN / COMMIT / ABORT | OK |
| HSET hash field value | 1 new field, 0 overwritten |
| HGET hash field | value or (nil) |
| HGETALL hash | space-separated field/value pairs |
| LPUSH key value / RPUSH key value | new list length |
| LRANGE key start stop | space-separated elements, inclusive; negative indices supported |
| INCR key / DECR key | new integer value |
| FLUSHDB | OK |
| EXIT | no output |

Invalid commands emit ERR followed by a message. Gradebot's exact expected output conventions were not supplied; the above protocol is an explicit design choice and may need adjustment to match its rubric.

## Architecture
A custom linear index uses a list of Entry records; hash fields use lists of pairs. No dict/map stores application data. Each committed mutation batch is serialized as a newline-terminated JSON array appended to data.db, flushed and fsynced before success is returned. Startup replays complete batches in order; incomplete trailing records are truncated before new writes. A transaction stages changes in a separate index and persists the batch only at COMMIT. ABORT and process exit discard uncommitted changes. TTL uses absolute Unix timestamps so restart does not reset expiration. FLUSHDB appends a clear operation rather than truncating the log, preserving append-only behavior. The database is designed for one process at a time, not concurrent writers; it does not provide compaction or checksummed corruption recovery.

## Testing
Run `python -m unittest discover -s tests -v`. The tests exercise the CLI as a subprocess, in isolated temporary directories. For linting: `python -m pip install ruff` then `python -m ruff check .`. GitHub Actions runs both on push and pull requests. Do not commit data.db.

## Gradebot and submission
Open the instructor-provided Gradebot app. Select the KV Store Project 1 test suite, set the working directory to this project folder and the launch command to `python kvstore.py` (or the working Python command on your machine). Run the tests. Check any output-format mismatches against the official tester. Capture the real rubric table with EUID sk3721 visible and save as gradebot_screenshot.png in the repository root. Do not substitute local unit tests for Gradebot evidence.

Create an empty public GitHub repository, then from this directory run:

```sh
git init
git add .
git commit -m "Implement persistent key-value database"
# After running Gradebot and adding its actual screenshot:
git add gradebot_screenshot.png
git commit -m "Add Gradebot rubric evidence"
git tag project
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO.git
git push -u origin main
git push origin project
```
Submit the public GitHub repository URL. The included local tests are not proof of official Gradebot results.

Reference: https://build-your-own.org/database/ — the course assignment permits a simpler custom index than the book's B+tree.
