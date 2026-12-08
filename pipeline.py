"""Préparer, évaluer et publier les prévisions trimestrielles."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urljoin, urlsplit
import zipfile

from filelock import FileLock
import pandas as pd
import requests
import yaml

from audit import evaluate, observations

ROOT = Path(__file__).resolve().parent
SOURCE = "https://data.gov.ma/data/fr/dataset/parc-de-l-internet-2006-2022"
CATALOG = "https://data.gov.ma/data/api/3/action/package_show?id=parc-de-l-internet-2006-2022"
METHODS = ("dernier_parc", "tendance_4t", "ridge")
LIMIT = 5 * 1024 * 1024

def atomic_write(path, body):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(body)
        temp_path = Path(temp.name)
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)

def write_json(path, data):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())

def version_snapshot(state, snapshot):
    env = {**os.environ, "DVC_SITE_CACHE_DIR": str((state / ".dvc" / "site-cache").resolve())}
    command = [sys.executable, "-m", "dvc"]
    if not (state / ".dvc" / "config").is_file():
        subprocess.run([*command, "init", "--no-scm"], cwd=state, env=env, check=True)
    subprocess.run([*command, "add", str(snapshot.relative_to(state))], cwd=state, env=env, check=True)

def official_bytes(url):
    for _ in range(4):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in {"data.gov.ma", "www.data.gov.ma"}:
            raise ValueError("Adresse hors du portail ANRT")
        with requests.get(url, timeout=(10, 35), allow_redirects=False, stream=True) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > LIMIT:
                    raise ValueError("Taille de téléchargement inattendue")
            return bytes(data)
    raise ValueError("Trop de redirections depuis le portail")

def download():
    result = json.loads(official_bytes(CATALOG))["result"]
    resources = [entry for entry in result["resources"] if entry.get("format", "").upper() == "XLSX"]
    latest = max(resources, key=lambda item: item.get("last_modified") or item.get("created") or "")
    return official_bytes(latest["url"])

def evaluated(table, raw, params):
    counts, config = params["evaluation"], params["model"]
    summary, replay, estimator = evaluate(
        table, hashlib.sha256(raw).hexdigest(), counts["train_quarters"],
        counts["test_quarters"], config["alpha"], config["growth_window"],
    )
    scaler = estimator.named_steps["standardscaler"]
    ridge = estimator.named_steps["ridge"]
    weights = ridge.coef_ / scaler.scale_
    summary["ridge"] = {
        "features": scaler.feature_names_in_.tolist(),
        "coefficients": weights.tolist(),
        "intercept": float(ridge.intercept_ - weights @ scaler.mean_),
    }
    return summary, replay

def decide(summary, incumbent):
    other = set(METHODS) - {"ridge"}
    validation, test = summary["mae"]["validation"], summary["mae"]["test"]
    reference = min(sorted(other), key=validation.get)
    if all(validation["ridge"] < validation[m] and test["ridge"] < test[m] for m in other):
        return "ridge", "Ridge a réduit l’erreur sur les deux fenêtres face aux références."
    # Face à un Ridge déjà en service, le remplacer uniquement si la référence
    # améliore les deux fenêtres. Un nouveau trimestre actualise toute méthode retenue.
    if incumbent == "ridge" and (validation[reference] >= validation["ridge"] or test[reference] >= test["ridge"]):
        return incumbent, "La référence ne justifie pas un remplacement sur les deux fenêtres."
    if incumbent != "ridge" and (validation[reference] > validation[incumbent] or test[reference] > test[incumbent]):
        reference = incumbent
    return reference, "Ridge ne franchit pas les critères de promotion sur les deux fenêtres."

def log_tracking(uri, summary, records, method, config):
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("Fibre Maroc")
    with TemporaryDirectory() as directory:
        spec = Path(directory) / "modele.json"
        write_json(spec, {"method": method, "ridge": summary["ridge"]})
        with mlflow.start_run(run_name=summary["dernier_trimestre"]) as run:
            mlflow.log_params({"method": method, **config["model"], **config["evaluation"]})
            mlflow.set_tags({"source_sha256": summary["sha256"], "trimestre": summary["dernier_trimestre"]})
            mlflow.log_metrics({
                f"mae_{phase}_{name}": metric
                for phase, methods in summary["mae"].items() for name, metric in methods.items()
            })
            mlflow.log_dict(records, "rejeu.json")
            mlflow.log_dict(summary, "evaluation.json")
            info = mlflow.pyfunc.log_model(
                name="prevision-ftth",
                python_model=str(ROOT / "registered_model.py"),
                artifacts={"spec": str(spec)},
                registered_model_name="fibre-maroc",
                signature=mlflow.models.infer_signature(
                    pd.DataFrame({col: [1.0] for col in ["parc_ftth", *summary["ridge"]["features"]]}),
                    pd.Series([1.0]),
                ),
                pip_requirements=[f"mlflow=={mlflow.__version__}", f"pandas=={pd.__version__}"],
            )
            version = info.registered_model_version
            MlflowClient().set_registered_model_alias("fibre-maroc", "champion", version)
            return {"run_id": run.info.run_id, "version": version}

def refresh(state, input_path, params, seed=None, track_snapshot=True):
    state.mkdir(parents=True, exist_ok=True)
    with FileLock(str(state / ".publication.lock"), timeout=0):
        active = state / "active.json"
        initial = active if active.is_file() else seed
        history = json.loads(initial.read_text(encoding="utf-8")) if initial else None
        raw = input_path.read_bytes() if input_path else download()
        if len(raw) > LIMIT or not zipfile.is_zipfile(io.BytesIO(raw)):
            raise ValueError("Réponse source invalide. Un classeur XLSX est attendu.")
        table = observations(io.BytesIO(raw))
        summary, replay = evaluated(table, raw, params)
        previous = history["latest"]["quarter"] if history else None
        if previous and summary["dernier_trimestre"] <= previous:
            print(f"Déjà à jour ({previous}).")
            return
        snapshots = state / "snapshots"
        snapshots.mkdir(exist_ok=True)
        snapshot = snapshots / f"{summary['sha256']}.xlsx"
        if not snapshot.is_file():
            atomic_write(snapshot, raw)
        if track_snapshot:
            version_snapshot(state, snapshot)
        method, decision = decide(summary, history["forecast"]["method"] if history else "tendance_4t")
        forecast = {"quarter": summary["prochain_trimestre"], "value": summary["previsions"][method],
                    "method": method, "based_on": summary["dernier_trimestre"],
                    "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "release": summary["sha256"][:12]}
        archived = [*history["issued"], history["forecast"]] if history else []
        points = [{"quarter": str(q), "ftth": None if pd.isna(row.ftth) else int(row.ftth),
                   "adsl": None if pd.isna(row.adsl) else int(row.adsl)} for q,row in table.iterrows()]
        actuals = {row["quarter"]: row["ftth"] for row in points}
        verified = []
        for item in archived:
            actual = actuals.get(item["quarter"])
            if actual is not None:
                verified.append({**item, "actual": actual, "error": abs(actual - item["value"])})
        records = replay.round(2).to_dict(orient="records")
        uri = os.getenv("MLFLOW_TRACKING_URI")
        tracking = log_tracking(uri, summary, records, method, params) if uri else None
        payload = {"source": SOURCE, "sha256": summary["sha256"], "latest": points[-1],
                   "series": points, "forecast": forecast, "issued": archived, "verified": verified,
                   "mae": summary["mae"], "counts": {"validation": summary["validation"], "test": summary["test"]},
                   "replay": records, "decision": decision, "tracking": tracking}
        releases = state / "releases"
        releases.mkdir(exist_ok=True)
        write_json(releases / f"{forecast['release']}.json", payload)
        write_json(active, payload)
        print(f"{forecast['quarter']} : {forecast['value']} abonnements ({method}).")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "evaluate", "refresh"))
    parser.add_argument("--state", type=Path, default=Path("state"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--seed", type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(Path("params.yaml").read_text(encoding="utf-8"))
    workbook = args.input or Path("data/parc_internet.xlsx")
    if args.action == "refresh":
        refresh(args.state, args.input, config, args.seed)
        return
    build = Path("build")
    build.mkdir(exist_ok=True)
    if args.action == "prepare":
        observations(workbook).to_csv(build / "observations.csv", index_label="trimestre")
        return
    table = pd.read_csv(build / "observations.csv", index_col="trimestre").astype("Int64")
    table.index = pd.PeriodIndex(table.index, freq="Q")
    summary, replay = evaluated(table, workbook.read_bytes(), config)
    write_json(build / "evaluation.json", summary)
    replay.to_csv(build / "rejeu.csv", index=False, float_format="%.2f")

if __name__ == "__main__":
    main()
