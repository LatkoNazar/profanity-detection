import subprocess
from importlib.metadata import version
from pathlib import Path


def create_run(state, experiment, tags):
    from mlflow import MlflowClient

    state = Path(state).resolve()
    state.mkdir(parents=True, exist_ok=True)
    client = MlflowClient(tracking_uri=f"sqlite:///{state}/mlflow.db")
    existing = client.get_experiment_by_name(experiment)
    experiment_id = existing.experiment_id if existing else client.create_experiment(
        experiment, artifact_location=(state / "artifacts").as_uri())
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent,
                              capture_output=True, text=True)
    metadata = {
        **tags,
        "mlflow.source.git.commit": revision.stdout.strip() or "unknown",
        "mlflow_version": version("mlflow"),
    }
    return client, client.create_run(experiment_id, tags=metadata).info.run_id
