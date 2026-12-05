"""Collect and compare evidence from fresh, instrumented PostgreSQL study instances."""

from collections import Counter, defaultdict
import base64
import hashlib
import json
import re
import secrets
import statistics
import time


class UnsupportedDiagnosis(Exception):
    """The requested collector cannot run with this backend or configuration."""


class InsufficientEvidence(Exception):
    """The capture cannot support a comparison."""


# The server logs the actual selected plans. Expressions, parameters, SQL, aliases and
# application log messages are private. Project only plan shape and schema identifiers.
def identifier(value):
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,62}", value):
        return value
    return "identifier-" + hashlib.sha256(value.encode()).hexdigest()[:12]


def plan_shape(node, depth=0):
    if depth >= 32:
        raise InsufficientEvidence("query plan exceeded the nesting limit")
    result = {"node": node["Node Type"]}
    for source, key in (("Schema", "schema"), ("Relation Name", "relation"), ("Index Name", "index")):
        if source in node:
            result[key] = identifier(node[source])
    if children := node.get("Plans"):
        result["children"] = [plan_shape(child, depth + 1) for child in children]
    return result


def relations(plan):
    names = set()
    if "relation" in plan:
        names.add(plan.get("schema", "") + "." + plan["relation"])
    for child in plan.get("children", []):
        names.update(relations(child))
    return names


def plan_nodes(plan):
    yield plan["node"] + (" " + plan["index"] if "index" in plan else "")
    for child in plan.get("children", []):
        yield from plan_nodes(child)


# pg_stat_statements(false) suppresses query text on the server.
METRICS = (
    "calls",
    "total_exec_time",
    "rows",
    "shared_blks_hit",
    "shared_blks_read",
    "shared_blks_dirtied",
    "shared_blks_written",
    "temp_blks_read",
    "temp_blks_written",
    "blk_read_time",
    "blk_write_time",
)
STATS = (
    """
SELECT coalesce(json_agg(s), '[]') FROM (
    SELECT queryid::text AS id, """
    + ", ".join(f"sum({key}) AS {key}" for key in METRICS)
    + """
    FROM public.pg_stat_statements(false)
    WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND toplevel AND calls > 0 GROUP BY queryid ORDER BY queryid LIMIT 257
) s
"""
)
LOG_POSITION = "SELECT (pg_stat_file(pg_current_logfile('jsonlog'))).size"
MAX_LOG_BYTES = 2 * 1024 * 1024


class PostgresDiagnosis:
    name = "postgresql-statements"

    def __init__(self, backend):
        self.backend = backend
        self.windows = {}

    def validate(self, cfg):
        if cfg["measurement"]["requests"] > 1000:
            raise UnsupportedDiagnosis(
                "PostgreSQL plan capture supports up to 1,000 requests per replay"
            )

    def model(self, revision):
        path = self.backend.work / (revision + ".diagnostic.compose.json")
        if path.exists():
            return path
        model = json.loads(self.backend.models[revision].read_bytes())
        db = model["services"][self.backend.settings["database"]]
        if db.get("command") not in (None, ["postgres"]) or db.get("entrypoint") is not None:
            raise UnsupportedDiagnosis(
                "the PostgreSQL adapter requires the image's standard server startup"
            )
        log_dir = f"/run/{self.backend.prefix}-pglog"
        db["tmpfs"] = [log_dir + ":rw,noexec,nosuid,nodev,size=8m,mode=1777"]
        settings = {
            "shared_preload_libraries": "pg_stat_statements,auto_explain",
            "compute_query_id": "on",
            "pg_stat_statements.track_utility": "off",
            "track_io_timing": "on",
            "auto_explain.log_min_duration": "0",
            "auto_explain.log_format": "json",
            "auto_explain.log_verbose": "on",
            "auto_explain.log_analyze": "off",
            "logging_collector": "on",
            "log_destination": "jsonlog",
            "log_directory": log_dir,
            "log_filename": "capture.log",
            "log_rotation_age": "0",
            "log_rotation_size": "0",
        }
        db["command"] = ["postgres"]
        for key, value in settings.items():
            db["command"] += ["-c", key + "=" + value]
        self.backend.write_json(path, model)
        return path

    def query(self, cid, sql, log, operation="PostgreSQL diagnostic query"):
        # The cid has already been checked against this project's database image and labels.
        # Observer SQL must neither appear in the measured counters nor instrument itself.
        flags = "-c pg_stat_statements.track=none -c auto_explain.log_min_duration=-1"
        args = self.backend.psql(cid, options=flags)
        return self.backend.command(
            [*args, "-c", sql], log, operation=operation, capture=True, timeout=20
        )

    def log_bytes(self, cid, log, start, end):
        if not 0 <= end - start <= MAX_LOG_BYTES:
            raise InsufficientEvidence("PostgreSQL plan log exceeded the bounded diagnostic window")
        sql = f"SELECT encode(pg_read_binary_file(pg_current_logfile('jsonlog'), {start}, {end - start}), 'base64')"
        return base64.b64decode(self.query(cid, sql, log))

    def log_mark(self, cid, log):
        # Cursor positions alone can race the asynchronous collector. Read back a unique
        # server-emitted record before accepting either edge of a completed capture.
        offset = int(self.query(cid, LOG_POSITION, log))
        marker = "spe-" + secrets.token_hex(16)
        self.query(cid, f"DO $$ BEGIN RAISE LOG '{marker}'; END $$", log)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            end = int(self.query(cid, LOG_POSITION, log))
            position = offset
            for line in self.log_bytes(cid, log, offset, end).splitlines(keepends=True):
                position += len(line)
                if (
                    marker.encode() in line
                    and line.endswith(b"\n")
                    and json.loads(line).get("message") == marker
                ):
                    return position
            time.sleep(0.05)
        raise InsufficientEvidence("PostgreSQL did not flush the diagnostic log marker")

    def before(self, row, cid, log):
        version = int(
            self.query(
                cid,
                "SHOW server_version_num",
                log,
                "connect to the owned database with permission to set collector options",
            )
        )
        if version // 10000 != 16:
            raise UnsupportedDiagnosis("the statement and I/O counter adapter supports PostgreSQL 16")
        self.query(
            cid,
            "CREATE EXTENSION IF NOT EXISTS pg_stat_statements WITH SCHEMA public",
            log,
            "enable bundled pg_stat_statements in the study database",
        )
        self.query(
            cid, "SELECT public.pg_stat_statements_reset()", log, "reset owned statement counters"
        )
        reset = self.query(cid, "SELECT stats_reset FROM public.pg_stat_statements_info", log)
        return self.log_mark(cid, log), reset

    def after(self, row, cid, log, cursor):
        start, reset = cursor
        stats = json.loads(self.query(cid, STATS, log))
        if len(stats) > 256:
            raise InsufficientEvidence("diagnostic window exceeded 256 distinct statements")
        if (
            self.query(
                cid, "SELECT dealloc || '/' || stats_reset FROM public.pg_stat_statements_info", log
            )
            != "0/" + reset
        ):
            raise InsufficientEvidence(
                "PostgreSQL reset or evicted statement counters during the window"
            )
        counters = {s.pop("id"): s for s in stats}
        counts = Counter({qid: s["calls"] for qid, s in counters.items()})
        if not counts:
            raise InsufficientEvidence(
                "no top-level database statements completed in the diagnostic window"
            )
        raw = self.log_bytes(cid, log, start, self.log_mark(cid, log))
        variants = defaultdict(Counter)
        observed = Counter()
        for line in raw.splitlines():
            event = json.loads(line)
            if event.get("dbname") != self.backend.settings["dbname"] or "query_id" not in event:
                continue
            duration, marker, body = event.get("message", "").partition("  plan:\n")
            if (
                marker
                and re.fullmatch(r"duration: [\d.]+ ms", duration)
                and event.get("backend_type") == "client backend"
            ):
                # jsonlog can print an unsigned ID. Export the bigint used by pg_stat_statements.
                raw_id = event["query_id"]
                qid = str(raw_id - (1 << 64) if raw_id >= 1 << 63 else raw_id)
                shape = plan_shape(json.loads(body)["Plan"])
                variants[qid][json.dumps(shape, sort_keys=True)] += 1
                observed[qid] += 1
        if observed != counts:
            raise InsufficientEvidence("logged plans did not reconcile with statement execution counts")

        self.windows[row["instance"]] = {
            "revision": row["revision"],
            "dataset_sha256": row["dataset_sha256"],
            "database_container": cid,
            "application_container": row["containers"][self.backend.settings["app"]]["id"],
            "statements": [
                dict(
                    query_id=qid,
                    **values,
                    plans=[
                        {"calls": count, "shape": json.loads(shape)}
                        for shape, count in sorted(variants[qid].items())
                    ],
                )
                for qid, values in counters.items()
            ],
        }

    def summarize(self, captures):
        # A changed predicate can have a different PostgreSQL query ID. Compare totals
        # for statements touching the exact same relation set, never equate SQL by ID.
        groups = defaultdict(dict)
        for capture in captures:
            per_window = defaultdict(Counter)
            for statement in self.windows[capture["instance"]]["statements"]:
                tables = {tuple(sorted(relations(plan["shape"]))) for plan in statement["plans"]}
                if len(tables) == 1 and (key := tables.pop()):
                    per_window[key].update({k: statement[k] for k in METRICS})
            for key, totals in per_window.items():
                groups[key][capture["instance"]] = {
                    k: v / capture["completed_operations"] for k, v in totals.items()
                }
        comparisons = []
        for tables, windows in groups.items():
            if len(windows) != len(captures):
                continue
            arms = {
                arm: [windows[c["instance"]] for c in captures if c["arm"] == arm]
                for arm in ("baseline", "candidate")
            }
            values = {
                arm: {k: statistics.mean(w[k] for w in rows) for k in METRICS}
                for arm, rows in arms.items()
            }
            deltas = [
                c["total_exec_time"] - b["total_exec_time"]
                for b, c in zip(arms["baseline"], arms["candidate"], strict=True)
            ]
            comparisons.append(
                dict(relations=list(tables), per_operation=values, paired_exec_ms_deltas=deltas)
            )
        comparisons.sort(key=lambda row: statistics.mean(row["paired_exec_ms_deltas"]), reverse=True)
        suspect = next((row for row in comparisons if min(row["paired_exec_ms_deltas"]) > 0), None)
        return comparisons, suspect

    def report(self, captures):
        comparisons, suspect = self.summarize(captures)
        doc = dict(
            windows=[dict(**c, **self.windows[c["instance"]]) for c in captures],
            comparisons=comparisons,
            suspect=suspect["relations"] if suspect else None,
            status="observed" if suspect else "inconclusive",
        )
        for window in doc["windows"]:
            for statement in window["statements"]:
                statement["per_operation"] = {
                    key: statement[key] / window["completed_operations"] for key in METRICS
                }
        if not suspect:
            return doc, "No relation group had higher statement execution time in both diagnostic pairs."
        target = suspect["relations"]
        values = suspect["per_operation"]
        lines = ["Suspected database contributor: " + ", ".join(target)]
        for arm in ("baseline", "candidate"):
            nodes = set()
            query_cost = Counter()
            for cap in doc["windows"]:
                if cap["arm"] == arm:
                    for statement in cap["statements"]:
                        for plan in statement["plans"]:
                            if sorted(relations(plan["shape"])) == target:
                                nodes.update(plan_nodes(plan["shape"]))
                        if all(sorted(relations(p["shape"])) == target for p in statement["plans"]):
                            query_cost[statement["query_id"]] += statement["per_operation"][
                                "total_exec_time"
                            ]
            lines.append(
                f"{arm.capitalize()} used {values[arm]['total_exec_time']:.3f} ms of PostgreSQL execution "
                f"per completed operation. Observed plan nodes included {', '.join(sorted(nodes))}."
            )
            if query_cost:
                lines.append(
                    f"Highest-cost pg_stat_statements query ID in this group: {query_cost.most_common(1)[0][0]}."
                )
        lines.append(
            "Both diagnostic pairs showed an increase. These database-wide counters can include background "
            "activity and concurrent execution. They do not partition endpoint latency or establish causation."
        )
        return doc, "\n".join(lines)
