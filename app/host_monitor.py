"""Authenticated JSON endpoint for the dashboard's live host monitor."""
from flask import jsonify
from .web import app, auth
from .host_metrics import get_host_metrics


@app.get("/api/host-stats")
@auth
def host_stats_api():
    try:
        return jsonify(get_host_metrics())
    except Exception:
        app.logger.exception("host metrics collection failed")
        return jsonify({"error": "metrics_unavailable"}), 503
