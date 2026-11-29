import sqlite3

from pyramid.view import view_config
from sqlalchemy.exc import SQLAlchemyError

try:
    from .logic_service import EvaluationLogicService
except ImportError:
    from logic_service import EvaluationLogicService

DB_ERRORS = (RuntimeError, sqlite3.Error, SQLAlchemyError, OSError)
_service = None


def get_service():
    global _service
    if _service is None:
        _service = EvaluationLogicService()
    return _service


def _message(err):
    return str(err.args[0]) if err.args else str(err)


def _fail(request, status, message):
    request.response.status = status
    return {"error": message}


def _db_fail(request, err):
    status = 503 if isinstance(err, FileNotFoundError) else 500
    return _fail(request, status, f"Datenbankfehler: {_message(err)}")


def _evaluations_from_runs(runs):
    groups = {}
    for run in runs:
        groups.setdefault(run.get("evaluation_id"), []).append(run)
    result = []
    for key, items in groups.items():
        last = items[0]
        result.append({
            "id": key,
            "name": last.get("evaluation"),
            "testset_hash": last.get("testset_hash"),
            "run_count": len(items),
            "case_count": sum(r.get("aggregate", {}).get("total", 0) for r in items),
            "last_run": {
                "id": last.get("id"),
                "status": last.get("status"),
                "started_at": last.get("started_at"),
            },
        })
    return sorted(result, key=lambda e: str(e.get("name") or ""))


@view_config(route_name="evaluations", request_method="GET", renderer="json")
def evaluations_view(request):
    try:
        service = get_service()
        if hasattr(service, "list_evaluations"):
            evaluations = service.list_evaluations()
        else:
            evaluations = _evaluations_from_runs(service.list_runs())
    except DB_ERRORS as err:
        return _db_fail(request, err)
    return {"count": len(evaluations), "evaluations": evaluations}


@view_config(route_name="runs", request_method="GET", renderer="json")
def runs_view(request):
    run_id = (request.params.get("run_id") or "").strip()
    testset = (
        request.params.get("testset_hash") or request.params.get("evaluation") or ""
    ).strip()
    try:
        runs = get_service().list_runs(testset or None)
    except (KeyError, ValueError) as err:
        return _fail(request, 404, _message(err))
    except DB_ERRORS as err:
        return _db_fail(request, err)
    if run_id:
        runs = [r for r in runs if str(r.get("id", "")).startswith(run_id)]
    return {"count": len(runs), "runs": runs}


@view_config(route_name="run_detail", request_method="GET", renderer="json")
def run_detail_view(request):
    run_id = request.matchdict.get("run_id")
    if not run_id:
        return _fail(request, 404, "Run-ID fehlt")
    try:
        return get_service().get_run(run_id)
    except (KeyError, ValueError) as err:
        return _fail(request, 404, _message(err))
    except DB_ERRORS as err:
        return _db_fail(request, err)
