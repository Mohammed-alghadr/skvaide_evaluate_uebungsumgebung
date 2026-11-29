import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import MetaData, Table, create_engine, inspect, select

DB_PATH = Path(__file__).resolve().parent / "ergebnisse.sqlite"
TABLE = "ergebnisse"
NO_TESTSET = "ohne-testset"

ALIASES = {
    "run_id": ["run_id"],
    "id": ["id"],
    "frage": ["frage"],
    "sollantwort": ["sollantwort"],
    "istantwort": ["istantwort"],
    "pruefung": ["prüfung", "pruefung"],
    "token_verbrauch": ["token_verbrauch"],
    "laufzeit_ms": ["laufzeit_ms"],
    "fehler": ["fehler"],
    "grundtyp": ["grundtyp"],
    "ausgefuehrt_am": ["ausgefuehrt_am", "ausgeführt_am"],
    "testset_hash": ["testset_hash"],
}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value):
    number = _num(value)
    return None if number is None else int(number)


def _passed(value):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "ja", "ok", "bestanden", "success"):
            return True
        if text in ("0", "false", "nein", "fehlgeschlagen", "failure"):
            return False
        return None
    return bool(value)


def _has_error(value):
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "0", "none", "null", "[]", "{}")


def _iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    try:
        return datetime.fromisoformat(str(value)).isoformat()
    except ValueError:
        return str(value)


def _percentile(sorted_values, p):
    if not sorted_values:
        return None
    index = max(0, math.ceil(p * len(sorted_values)) - 1)
    return sorted_values[index]


def _id_key(value):
    try:
        return (0, int(value), "")
    except (TypeError, ValueError):
        return (1, 0, str(value))


def _make_engine(path):
    if not path.exists():
        raise FileNotFoundError(f"Datenbank nicht gefunden: {path}")
    uri = path.as_uri() + "?mode=ro"
    return create_engine(
        "sqlite://",
        creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False),
    )


class EvaluationLogicService:
    def __init__(self, db_path=None):
        self.engine = _make_engine(Path(db_path) if db_path else DB_PATH)
        found = inspect(self.engine).get_table_names()
        if TABLE not in found:
            raise RuntimeError(f"Tabelle {TABLE} fehlt. Vorhanden: {sorted(found)}")
        self.table = Table(TABLE, MetaData(), autoload_with=self.engine)
        have = {c.name.lower(): c for c in self.table.columns}
        self.cols = {}
        for canon, alternatives in ALIASES.items():
            for alt in alternatives:
                if alt.lower() in have:
                    self.cols[canon] = have[alt.lower()]
                    break
        if "run_id" not in self.cols:
            raise RuntimeError("Spalte run_id fehlt")

    def inspect_schema(self):
        insp = inspect(self.engine)
        return {
            "tabellen": {
                t: [c["name"] for c in insp.get_columns(t)]
                for t in insp.get_table_names()
            },
            "zugeordnet": {canon: col.name for canon, col in self.cols.items()},
            "nicht_gefunden": [c for c in ALIASES if c not in self.cols],
        }

    def _fetch(self, where=None):
        stmt = select(self.table)
        if where is not None:
            stmt = stmt.where(where)
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [{canon: r[col] for canon, col in self.cols.items()} for r in rows]

    @staticmethod
    def _case(raw):
        failed = _has_error(raw.get("fehler"))
        passed = _passed(raw.get("pruefung"))
        if failed:
            status = "error"
        elif passed is True:
            status = "success"
        elif passed is False:
            status = "failure"
        else:
            status = "unknown"
        return {
            "id": raw.get("id"),
            "run_id": raw.get("run_id"),
            "grundtyp": raw.get("grundtyp"),
            "frage": raw.get("frage"),
            "sollantwort": raw.get("sollantwort"),
            "istantwort": raw.get("istantwort"),
            "pruefung": raw.get("pruefung"),
            "status": status,
            "laufzeit_ms": _num(raw.get("laufzeit_ms")),
            "token_verbrauch": _int(raw.get("token_verbrauch")),
            "fehler": raw.get("fehler") if failed else None,
            "ausgefuehrt_am": _iso(raw.get("ausgefuehrt_am")),
            "testset_hash": raw.get("testset_hash"),
        }

    @staticmethod
    def _summary(run_id, cases):
        latencies = sorted(c["laufzeit_ms"] for c in cases if c["laufzeit_ms"] is not None)
        count = lambda s: sum(1 for c in cases if c["status"] == s)
        total = len(cases)
        success = count("success")
        stamps = sorted(c["ausgefuehrt_am"] for c in cases if c["ausgefuehrt_am"])
        hashes = [c["testset_hash"] for c in cases if c["testset_hash"]]
        testset = hashes[0] if hashes else None
        errors = sorted({str(c["fehler"]) for c in cases if c["fehler"]})[:20]
        return {
            "id": run_id,
            "evaluation_id": testset or NO_TESTSET,
            "evaluation": f"Testset {str(testset)[:8]}" if testset else "Testset ohne Hash",
            "status": "error" if count("error") else "completed",
            "started_at": stamps[0] if stamps else None,
            "finished_at": stamps[-1] if stamps else None,
            "duration_seconds": round(sum(latencies) / 1000, 2) if latencies else None,
            "testset_hash": testset,
            "errors": errors,
            "aggregate": {
                "total": total,
                "success": success,
                "failure": count("failure"),
                "error": count("error"),
                "unknown": count("unknown"),
                "pass_rate": round(success / total, 4) if total else None,
                "latency_avg_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
                "latency_p50_ms": _percentile(latencies, 0.5),
                "latency_p95_ms": _percentile(latencies, 0.95),
                "tokens_total": sum(c["token_verbrauch"] or 0 for c in cases),
            },
        }

    def _grouped(self):
        grouped = {}
        for raw in self._fetch():
            grouped.setdefault(raw["run_id"], []).append(self._case(raw))
        return grouped

    def list_runs(self, evaluation=None):
        runs = [self._summary(rid, cases) for rid, cases in self._grouped().items()]
        if evaluation not in (None, "", "alle"):
            wanted = str(evaluation)
            runs = [
                r for r in runs
                if r["evaluation_id"] == wanted or (r["testset_hash"] or "").startswith(wanted)
            ]
            if not runs:
                raise KeyError(f"Evaluation {evaluation} nicht gefunden")
        return sorted(runs, key=lambda r: (r["started_at"] or "", str(r["id"])), reverse=True)

    def list_evaluations(self):
        groups = {}
        for run in self.list_runs():
            groups.setdefault(run["evaluation_id"], []).append(run)
        result = []
        for key, runs in groups.items():
            last = runs[0]
            result.append({
                "id": key,
                "name": last["evaluation"],
                "testset_hash": last["testset_hash"],
                "run_count": len(runs),
                "case_count": sum(r["aggregate"]["total"] for r in runs),
                "last_run": {
                    "id": last["id"],
                    "status": last["status"],
                    "started_at": last["started_at"],
                },
            })
        return sorted(result, key=lambda e: e["name"])

    def get_run(self, run_id):
        raws = self._fetch(self.cols["run_id"] == str(run_id))
        if not raws:
            raise KeyError(f"Run {run_id} nicht gefunden")
        cases = sorted((self._case(r) for r in raws), key=lambda c: _id_key(c["id"]))
        run = self._summary(raws[0]["run_id"], cases)
        run["case_results"] = cases
        return run


if __name__ == "__main__":
    print(json.dumps(EvaluationLogicService().inspect_schema(), indent=2, ensure_ascii=False))