"""Persistent key-value database with append-only storage."""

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
    """Represent a stored key, data type, value, and expiration."""

    key: str
    kind: str
    value: object
    expires: float | None = None


class Index:
    """Maintain records using a custom list-based index."""

    def __init__(self):
        self.entries = []

    def get(self, key):
        """Return the matching record if it has not expired."""
        for entry in self.entries:
            if entry.key == key:
                if entry.expires is None or entry.expires > time.time():
                    return entry
                return None
        return None

    def remove(self, key):
        """Remove the record matching the supplied key."""
        self.entries = [entry for entry in self.entries if entry.key != key]

    def put(self, entry):
        """Insert a record, replacing any previous record with its key."""
        self.remove(entry.key)
        self.entries.append(entry)

    def apply(self, operations):
        """Apply a sequence of committed storage operations."""
        for operation in operations:
            action = operation[0]

            if action == "clear":
                self.entries.clear()

            elif action == "del":
                self.remove(operation[1])

            elif action == "put":
                self.put(Entry(*operation[1:]))

            else:
                raise ValueError("invalid log operation")


class Database:
    """Manage persistent storage and database commands."""

    def __init__(self, path="data.db"):
        self.index = Index()
        self.pending = None
        self.staged = None
        self.path = path

        with open(path, "ab"):
            pass

        self.replay()

    def replay(self):
        """Recover committed records from the append-only database file."""
        valid_end = 0

        with open(self.path, "rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    break

                self.index.apply(json.loads(line))
                valid_end += len(line)

        if os.path.getsize(self.path) != valid_end:
            with open(self.path, "r+b") as stream:
                stream.truncate(valid_end)
                stream.flush()
                os.fsync(stream.fileno())

    @property
    def active(self):
        """Return the transaction index when a transaction is active."""
        return self.staged if self.pending is not None else self.index

    def persist(self, operations):
        """Append committed operations and synchronize them to disk."""
        if not operations:
            return

        record = (
            json.dumps(
                operations,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")

        with open(self.path, "ab") as stream:
            stream.write(record)
            stream.flush()
            os.fsync(stream.fileno())

        self.index.apply(operations)

    def write(self, operations):
        """Persist operations immediately or stage them in a transaction."""
        if self.pending is None:
            self.persist(operations)

        else:
            self.pending.extend(copy.deepcopy(operations))
            self.staged.apply(copy.deepcopy(operations))

    def put(self, key, kind, value, expires=None):
        """Store a typed value with an optional expiration timestamp."""
        self.write([["put", key, kind, value, expires]])

    def close(self):
        """Discard uncommitted changes before closing the database."""
        self.pending = None
        self.staged = None

    def lookup(self, key, kind):
        """Retrieve a record and verify its expected data type."""
        entry = self.active.get(key)

        if entry is not None and entry.kind != kind:
            raise ValueError("wrong type")

        return entry

    def validate_arguments(self, command, args):
        """Validate argument counts before executing database commands."""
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
            ("LPOP", 1),
            ("RPOP", 1),
            ("LLEN", 1),
            ("INCR", 1),
            ("DECR", 1),
            ("FLUSHDB", 0),
            ("EXIT", 0),
        ]

        for name, count in fixed:
            if command == name and len(args) != count:
                raise ValueError("wrong number of arguments")

    def execute(self, command, args):
        """Execute a command and return its standard output response."""
        command = command.upper()

        self.validate_arguments(command, args)

        if command == "SET":
            self.put(args[0], "string", args[1])
            return "OK"

        if command == "GET":
            entry = self.lookup(args[0], "string")
            return entry.value if entry else ""

        if command == "DEL":
            exists = self.active.get(args[0]) is not None

            self.write([["del", args[0]]])

            return str(int(exists))

        if command == "EXISTS":
            exists = self.active.get(args[0]) is not None
            return str(int(exists))

        if command == "MSET":
            if not args or len(args) % 2:
                raise ValueError("expected key/value pairs")

            operations = [
                ["put", args[i], "string", args[i + 1], None]
                for i in range(0, len(args), 2)
            ]

            self.write(operations)
            return "OK"

        if command == "MGET":
            if not args:
                raise ValueError("expected keys")

            results = []

            for key in args:
                entry = self.active.get(key)

                if entry is None or entry.kind != "string":
                    results.append("(nil)")
                else:
                    results.append(str(entry.value))

            return "\n".join(results)

        if command == "EXPIRE":
            seconds = int(args[1])
            entry = self.active.get(args[0])

            if entry is None:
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

            if entry is None:
                return "-2"

            if entry.expires is None:
                return "-1"

            remaining = math.ceil(entry.expires - time.time())

            return str(max(0, remaining))

        if command == "RANGE":
            start, end = args

            keys = sorted(
                entry.key
                for entry in self.active.entries
                if (not start or entry.key >= start)
                and (not end or entry.key <= end)
                and self.active.get(entry.key) is not None
            )

            return "\n".join(keys + ["END"])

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

            self.pending = None
            self.staged = None

            return "OK"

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

            fields.append(
                [
                    args[1],
                    args[2],
                ]
            )

            self.put(
                args[0],
                "hash",
                fields,
                entry.expires if entry else None,
            )

            return "1"

        if command in ("LPUSH", "RPUSH", "LRANGE"):
            entry = self.lookup(args[0], "list")

            values = list(entry.value) if entry else []

            if command == "LRANGE":
                start = int(args[1])
                stop = int(args[2])
                length = len(values)

                if start < 0:
                    start = max(0, length + start)

                if stop < 0:
                    stop = length + stop

                stop = min(stop, length - 1)

                if stop < start or start >= length:
                    return ""

                return "\n".join(values[start : stop + 1])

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

        if command in ("LPOP", "RPOP"):
            key = args[0]
            entry = self.lookup(key, "list")

            if entry is None or not entry.value:
                return "(nil)"

            values = list(entry.value)

            if command == "LPOP":
                result = values.pop(0)

            else:
                result = values.pop()

            if values:
                self.put(
                    key,
                    "list",
                    values,
                    entry.expires,
                )

            else:
                self.write([["del", key]])

            return result

        if command == "LLEN":
            entry = self.lookup(args[0], "list")

            return str(len(entry.value) if entry else 0)

        if command in ("INCR", "DECR"):
            entry = self.lookup(
                args[0],
                "string",
            )

            number = int(entry.value) if entry else 0

            if command == "INCR":
                number += 1

            else:
                number -= 1

            self.put(
                args[0],
                "string",
                str(number),
                entry.expires if entry else None,
            )

            return str(number)

        if command == "FLUSHDB":
            self.write([["clear"]])

            return "OK"

        if command == "EXIT":
            return None

        raise ValueError("unknown command")


def main():
    """Read commands from STDIN and flush responses to STDOUT."""

    try:
        database = Database()

    except (OSError, ValueError) as error:
        print(
            f"ERR database initialization failed: {error}",
            flush=True,
        )
        return

    try:
        for line in sys.stdin:
            try:
                parts = shlex.split(
                    line,
                    comments=False,
                )

                if not parts:
                    continue

                result = database.execute(
                    parts[0],
                    parts[1:],
                )

                if result is None:
                    break

                print(result, flush=True)

            except (ValueError, TypeError, IndexError) as error:
                print(
                    f"ERR {error}",
                    flush=True,
                )

            except OSError:
                print(
                    "ERR storage operation failed",
                    flush=True,
                )

    except KeyboardInterrupt:
        pass

    finally:
        database.close()


if __name__ == "__main__":
    main()
