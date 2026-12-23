"""Repository factory and Flask extension helper."""

from __future__ import annotations

from flask import Flask, current_app

from services.dynamodb_repository import DynamoDBRepository
from services.local_repository import LocalRepository
from services.repository_base import BaseRepository
from services.seed_data import seed_local_repository


def init_data_service(app: Flask) -> BaseRepository:
    """Create and attach the configured repository adapter to the Flask app."""
    backend = app.config.get("DATA_BACKEND", "local").lower()

    if backend == "dynamodb":
        table_names = {
            "customers": app.config["DYNAMODB_CUSTOMERS_TABLE"],
            "tailors": app.config["DYNAMODB_TAILORS_TABLE"],
            "orders": app.config["DYNAMODB_ORDERS_TABLE"],
            "feedback": app.config["DYNAMODB_FEEDBACK_TABLE"],
            "escalations": app.config["DYNAMODB_ESCALATIONS_TABLE"],
        }
        repo: BaseRepository = DynamoDBRepository(
            region_name=app.config["AWS_REGION"],
            table_names=table_names,
            endpoint_url=app.config.get("DYNAMODB_ENDPOINT_URL"),
        )
        app.logger.info("Initialized DynamoDBRepository for region %s", app.config["AWS_REGION"])
    else:
        local_repo = LocalRepository(data_file=app.config.get("LOCAL_DATA_FILE"))
        if app.config.get("ENABLE_SEED_DATA") and local_repo.is_empty():
            seed_local_repository(local_repo, app.config, app.logger)
        repo = local_repo
        app.logger.info("Initialized LocalRepository (AWS-free development mode)")

    app.extensions["repository"] = repo
    return repo


def get_repo() -> BaseRepository:
    """Return the active repository from current Flask application context."""
    return current_app.extensions["repository"]
