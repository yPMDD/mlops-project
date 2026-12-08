"""Audit du classeur ANRT et prévisions à un trimestre. Usage : python audit.py parc_internet.xlsx"""
from pathlib import Path
import argparse
import hashlib
import json
import platform
from importlib.metadata import version

import numpy as np
import pandas as pd
from openpyxl import load_workbook
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

def observations(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = iter(workbook["Parc_Internet"].values)
        for row in rows:
            if row[0] and str(row[0]).startswith("Période") and "K" in row and "D" in row:
                break
        else:
            raise ValueError("Entête des indicateurs introuvable")
        ftth, adsl = row.index("K"), row.index("D")
        records = [(r[0], r[ftth], r[adsl]) for r in rows if r[0] is not None]
    finally:
        workbook.close()
    table = pd.DataFrame(records, columns=["trimestre", "ftth", "adsl"])
    parts = table.trimestre.str.extract(r"^T([1-4])-(\d{4})$")
    if parts.isna().any().any():
        raise ValueError("Période invalide")
    table.index = pd.PeriodIndex(parts[1] + "Q" + parts[0], freq="Q")
    if table.index.has_duplicates:
        raise ValueError("Trimestre dupliqué")
    table = table.sort_index()
    if not table.index.equals(pd.period_range(table.index.min(), table.index.max(), freq="Q")):
        raise ValueError("Trimestre manquant dans le calendrier")
    values = table[["ftth", "adsl"]].replace("NA", np.nan).apply(pd.to_numeric, errors="raise")
    values["adsl"] *= 1000
    if (values.dropna(how="all") < 0).any().any():
        raise ValueError("Parc négatif")
    return values.astype("Int64")

def forecast(history, alpha=1.0, window=4, include_model=False):
    # t est le dernier trimestre disponible. La cible du modèle est la variation de t à t+1.
    y = history.ftth.astype(float)
    a = history.adsl.astype(float)
    features = pd.DataFrame({"variation_ftth": y.diff(), "croissance_moyenne": y.diff(window)/window,
                             "variation_adsl": a.diff()})
    target = y.diff().shift(-1)
    valid = features.notna().all(axis=1) & target.notna()
    model = make_pipeline(StandardScaler(), Ridge(alpha=alpha))
    model.fit(features.loc[valid], target.loc[valid])
    level = y.iloc[-1]
    predictions = {"dernier_parc":level, "tendance_4t":level + features.iloc[-1,1],
                   "ridge":level + model.predict(features.tail(1))[0]}
    return (predictions, model) if include_model else predictions

def evaluate(table, digest, initial=24, holdout=4, alpha=1.0, window=4):
    if not table.ftth.notna().any():
        raise ValueError("Aucune observation FTTH")
    joint = table.loc[table.ftth.first_valid_index():]
    if joint.isna().any().any() or len(joint) <= initial + holdout:
        raise ValueError("Couverture commune insuffisante pour ce protocole")
    results = []
    for i in range(initial,len(joint)):
        results.append({"trimestre": str(joint.index[i]), "reel":int(joint.ftth.iloc[i]),
                        **forecast(joint.iloc[:i], alpha, window)})
    predictions = pd.DataFrame(results)
    predictions["phase"] = ["validation"]*(len(results)-holdout) + ["test"]*holdout
    scores={}
    for phase, data in predictions.groupby("phase"):
        scores[phase] = {key: round(float((data[key] - data.reel).abs().mean()),2)
                         for key in ("dernier_parc","tendance_4t","ridge")}
    chosen = min(scores["validation"], key=scores["validation"].get)
    upcoming, model = forecast(joint, alpha, window, include_model=True)
    summary = {"sha256": digest, "trimestres":len(table),
               "observations_ftth":int(table.ftth.count()),"observations_adsl":int(table.adsl.count()),
               "premier_ftth":str(joint.index[0]),"dernier_trimestre":str(joint.index[-1]),
               "validation": len(results)-holdout, "test":holdout,"mae":scores,"choix_sur_validation":chosen,
               "prochain_trimestre":str(joint.index[-1]+1),
               "previsions":{k:round(v) for k,v in upcoming.items()},
               "python":platform.python_version(),"versions":{k:version(k) for k in ["scikit-learn","pandas","numpy","openpyxl"]}}
    return summary, predictions, model

def run(path, out):
    table = observations(path)
    summary, predictions, _ = evaluate(table, hashlib.sha256(path.read_bytes()).hexdigest())
    out.mkdir(exist_ok=True,parents=True)
    table.to_csv(out/"observations.csv",index_label="trimestre")
    predictions.to_csv(out/"rejeu.csv",index=False,float_format="%.2f")
    (out/"resultats.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False))

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("classeur",type=Path)
    parser.add_argument("--sortie",type=Path,default=Path("resultats"))
    args=parser.parse_args()
    run(args.classeur,args.sortie)
