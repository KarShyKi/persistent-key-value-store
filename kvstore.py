"""Single-process append-only key-value database."""

import copy
import json
import math
import os
import shlex
import sys
import time
from dataclasses import dataclass


@dataclass
class Entry:
    key: str
    kind: str
    value: object
    expires: float | None = None


class Index:
    """Custom linear index without dictionaries or maps."""

    def __init__(self):
        self.entries = []

    def get(self, key):
        for entry in self.entries:
            if entry.key == key:
                if entry.expires is None or entry.expires > time.time():
                    return entry
                return None
        return None

    def remove(self, key):
        self.entries = [entry for entry in self.entries if entry.key != key]

    def put(self, entry):
        self.remove(entry.key)
        self.entries.append(entry)

    def apply(self, operations):
        for op in operations:
            if op[0] == "clear":
                self.entries.clear()

            elif op[0] == "del":
                self.remove(op[1])

            elif op[0] == "put":
                self.put(Entry(*op[1:]))

            else:
                raise ValueError("invalid log operation")


class Database:
    """Persistent key-value database with append-only storage."""

    def __init__(self, path="data.db"):
        self.index = Index()
        self.pending = None
        self.staged = None
        self.path = path

        # Create the database file if it does not exist.
        with open(path, "ab"):
            pass

        # Rebuild the index using complete log records.
        # Reading separately avoids append-mode positioning issues.
        valid_end = 0

        with open(path, "rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    break

                self.index.apply(json.loads(line))
                valid_end += len(line)

        # Remove an incomplete final record after an interrupted write.
        if os.path.getsize(path) != valid_end:
            with open(path, "r+b") as stream:
                stream.truncate(valid_end)
                stream.flush()
                os.fsync(stream.fileno())

    @property
    def active(self):
        return self.staged if self.pending is not None else self.index

    def persist(self, operations):
        """Immediately persist committed operations."""

        if not operations:
            return

        record = (
            json.dumps(
                operations,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()

        # Always append new records instead of overwriting old records.
        with open(self.path, "ab") as stream:
            stream.write(record)
            stream.flush()
            os.fsync(stream.fileno())

        self.index.apply(operations)

    def write(self, operations):
        """Persist immediately or stage inside a transaction."""

        if self.pending is None:
            self.persist(operations)

        else:
            self.pending.extend(copy.deepcopy(operations))
            self.staged.apply(copy.deepcopy(operations))

    def put(self, key, kind, value, expires=None):
        self.write([["put", key, kind, value, expires]])

    def close(self):
        """Discard any uncommitted transaction."""
        self.pending = self.staged = None

    def lookup(self, key, kind):
        entry = self.active.get(key)

        if entry is not None and entry.kind != kind:
            raise ValueError("wrong type")

        return entry

    def execute(self, command, args):
        command = command.upper()

        # Validate argument counts before changing the database.
        fixed = [
            ("SET", 2),
            ("GET", 1),
            ("DEL", 1),
            ("EXISTS", 1),
            ("EXPIRE", 2),
            ("TTL", 1),
            ("RANGE", 2),
            ("BEGIN", 0),
            ("COMMIT", 0),
            ("ABORT", 0),
            ("HSET", 3),
            ("HGET", 2),
            ("HGETALL", 1),
            ("LPUSH", 2),
            ("RPUSH", 2),
            ("LRANGE", 3),
            ("INCR", 1),
            ("DECR", 1),
            ("FLUSHDB", 0),
            ("EXIT", 0),
        ]

        for name, count in fixed:
            if command == name and len(args) != count:
                raise ValueError("wrong number of arguments")

        # ==========================================
        # BASIC COMMANDS
        # ==========================================

        if command == "SET":
            self.put(args[0], "string", args[1])
            return "OK"

        if command == "GET":
            entry = self.lookup(args[0], "string")
            return entry.value if entry else "(nil)"

        # ==========================================
        # DELETION AND EXISTENCE
        # ==========================================

        if command == "DEL":
            exists = self.active.get(args[0]) is not None
            self.write([["del", args[0]]])
            return str(int(exists))

        if command == "EXISTS":
            return str(int(self.active.get(args[0]) is not None))

        # ==========================================
        # MULTIPLE OPERATIONS
        # ==========================================

        if command == "MSET":
            if not args or len(args) % 2:
                raise ValueError("expected key/value pairs")

            self.write(
                [
                    ["put", args[i], "string", args[i + 1], None]
                    for i in range(0, len(args), 2)
                ]
            )

            return "OK"

        if command == "MGET":
            if not args:
                raise ValueError("expected keys")

            return " ".join(self.execute("GET", [key]) for key in args)

        # ==========================================
        # EXPIRATION
        # ==========================================

        if command == "EXPIRE":
            seconds = int(args[1])
            entry = self.active.get(args[0])

            if not entry:
                return "0"

            if seconds <= 0:
                self.write([["del", args[0]]])

            else:
                self.put(
                    entry.key,
                    entry.kind,
                    entry.value,
                    time.time() + seconds,
                )

            return "1"

        if command == "TTL":
            entry = self.active.get(args[0])

            if not entry:
                return "-2"

            if entry.expires is None:
                return "-1"

            return str(
                max(
                    0,
                    math.ceil(entry.expires - time.time()),
                )
            )

        # ==========================================
        # RANGE QUERIES
        # ==========================================

        if command == "RANGE":
            return " ".join(
                sorted(
                    entry.key
                    for entry in self.active.entries
                    if args[0] <= entry.key <= args[1] and self.active.get(entry.key)
                )
            )

        # ==========================================
        # TRANSACTIONS
        # ==========================================

        if command == "BEGIN":
            if self.pending is not None:
                raise ValueError("transaction already active")

            self.staged = copy.deepcopy(self.index)
            self.pending = []

            return "OK"

        if command in ("COMMIT", "ABORT"):
            if self.pending is None:
                raise ValueError("no active transaction")

            if command == "COMMIT":
                self.persist(self.pending)

            self.pending = self.staged = None

            return "OK"

        # ==========================================
        # HASH COMMANDS
        # ==========================================

        if command in ("HSET", "HGET", "HGETALL"):
            entry = self.lookup(args[0], "hash")
            fields = copy.deepcopy(entry.value) if entry else []

            if command == "HGETALL":
                return " ".join(item for pair in fields for item in pair)

            if command == "HGET":
                return next(
                    (pair[1] for pair in fields if pair[0] == args[1]),
                    "(nil)",
                )

            for pair in fields:
                if pair[0] == args[1]:
                    pair[1] = args[2]

                    self.put(
                        args[0],
                        "hash",
                        fields,
                        entry.expires,
                    )

                    return "0"

            fields.append([args[1], args[2]])

            self.put(
                args[0],
                "hash",
                fields,
                entry.expires if entry else None,
            )

            return "1"

        # ==========================================
        # LIST COMMANDS
        # ==========================================

        if command in ("LPUSH", "RPUSH", "LRANGE"):
            entry = self.lookup(args[0], "list")
            values = list(entry.value) if entry else []

            if command == "LRANGE":
                start = int(args[1])
                stop = int(args[2])
                n = len(values)

                start = max(0, n + start) if start < 0 else start
                stop = n + stop if stop < 0 else stop

                return " ".join(values[start : stop + 1]) if stop >= start else ""

            if command == "LPUSH":
                values.insert(0, args[1])

            else:
                values.append(args[1])

            self.put(
                args[0],
                "list",
                values,
                entry.expires if entry else None,
            )

            return str(len(values))

        # ==========================================
        # COUNTERS
        # ==========================================

        if command in ("INCR", "DECR"):
            entry = self.lookup(args[0], "string")

            number = int(entry.value) if entry else 0

            number += 1 if command == "INCR" else -1

            self.put(
                args[0],
                "string",
                str(number),
                entry.expires if entry else None,
            )

            return str(number)

        # ==========================================
        # DATABASE MANAGEMENT
        # ==========================================

        if command == "FLUSHDB":
            self.write([["clear"]])
            return "OK"

        if command == "EXIT":
            return None

        raise ValueError("unknown command")


def main():
    """Accept commands from STDIN and respond using STDOUT."""

    db = Database()

    try:
        for line in sys.stdin:
            try:
                parts = shlex.split(line, comments=False)

                if not parts:
                    continue

                result = db.execute(
                    parts[0],
                    parts[1:],
                )

                if result is None:
                    break

                print(result, flush=True)

            except ValueError as error:
                print(f"ERR {error}", flush=True)

    finally:
        db.close()


if __name__ == "__main__":
    main()
