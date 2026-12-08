"""Modèle de prévision accessible depuis le registre MLflow."""
import json
from pathlib import Path

from mlflow.models import set_model
from mlflow.pyfunc import PythonModel

class FibreForecast(PythonModel):
    def load_context(self, context):
        self.spec = json.loads(Path(context.artifacts["spec"]).read_text(encoding="utf-8"))

    def predict(self, context, model_input):
        level = model_input["parc_ftth"]
        if self.spec["method"] == "tendance_4t":
            return level + model_input["croissance_moyenne"]
        if self.spec["method"] == "ridge":
            spec = self.spec["ridge"]
            return level + spec["intercept"] + model_input[spec["features"]] @ spec["coefficients"]
        return level

set_model(FibreForecast())
