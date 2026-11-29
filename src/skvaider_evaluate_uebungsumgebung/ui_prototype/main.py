import os
from wsgiref.simple_server import make_server

from pyramid.config import Configurator
from pyramid.response import FileResponse

try:
    from .views import evaluations_view, run_detail_view, runs_view
except ImportError:
    from views import evaluations_view, run_detail_view, runs_view

HERE = os.path.dirname(os.path.abspath(__file__))


def index_view(request):
    return FileResponse(os.path.join(HERE, "index.html"), request=request)


def create_app():
    with Configurator() as config:
        config.add_route("home", "/")
        config.add_view(index_view, route_name="home", request_method="GET")

        config.add_route("evaluations", "/api/evaluations")
        config.add_view(
            evaluations_view,
            route_name="evaluations",
            request_method="GET",
            renderer="json",
        )

        config.add_route("runs", "/api/runs")
        config.add_view(
            runs_view,
            route_name="runs",
            request_method="GET",
            renderer="json",
        )

        config.add_route("run_detail", "/api/runs/{run_id}")
        config.add_view(
            run_detail_view,
            route_name="run_detail",
            request_method="GET",
            renderer="json",
        )

        config.add_static_view(name="static", path=HERE, cache_max_age=0)

        return config.make_wsgi_app()


if __name__ == "__main__":
    app = create_app()
    server = make_server("0.0.0.0", 8080, app)
    print("Pyramid server running on http://0.0.0.0:8080")
    server.serve_forever()
