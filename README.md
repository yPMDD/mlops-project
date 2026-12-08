# Fibre Maroc

Observatoire FTTH et ADSL avec prévision trimestrielle. Le projet utilise React, FastAPI, DVC et MLflow. Le déploiement local sur kind inclut PostgreSQL et un job de mise à jour ANRT.

![Aperçu du tableau de bord](docs/apercu.png)

## Démarrage sur un nouveau PC Windows

Installer Git et Docker Desktop avec le moteur WSL 2 en mode conteneurs Linux. Dans PowerShell, installer les outils manquants, puis ouvrir un nouveau terminal. [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) · [kind](https://kind.sigs.k8s.io/docs/user/quick-start/) · [kubectl](https://kubernetes.io/docs/tasks/tools/install-kubectl-windows/)

```powershell
winget install -e --id Git.Git
winget install -e --id Kubernetes.kind
winget install -e --id Kubernetes.kubectl
```

Démarrer Docker Desktop, puis vérifier le moteur et cloner le dépôt. Sur un clone déjà présent, entrer dans le dossier et utiliser `git pull --ff-only`.

```powershell
docker version
kind version
kubectl version --client
git clone https://github.com/yPMDD/mlops-project.git
cd mlops-project
powershell -NoProfile -ExecutionPolicy Bypass -File .\deployer.ps1
```

Le script construit les images Docker, crée le cluster kind local, démarre FastAPI, MLflow et PostgreSQL, puis initialise le modèle `champion` à partir du classeur fourni. Les dépendances Python et Node.js sont installées pendant le build des images. Le premier build télécharge les images et les dépendances. Le script vérifie ensuite le job ANRT, l’inférence du registre et le retour arrière de l’API.

Pour ouvrir les interfaces sur le PC, laisser ces deux commandes tourner dans deux terminaux PowerShell séparés.

```powershell
kubectl --context kind-fibre-maroc -n fibre-maroc port-forward svc/fibre-api 8000:80
```

```powershell
kubectl --context kind-fibre-maroc -n fibre-maroc port-forward svc/mlflow 5001:5000
```

Ouvrir le [tableau de bord](http://127.0.0.1:8000/), [Swagger](http://127.0.0.1:8000/docs) ou [MLflow](http://127.0.0.1:5001/). Dans MLflow, l’expérience **Fibre Maroc** et l’alias **champion** de **fibre-maroc** permettent de retrouver les résultats.

```powershell
kubectl --context kind-fibre-maroc -n fibre-maroc get deploy,jobs,cronjob
```

L’API doit afficher deux réplicas prêts. Une fois les images déjà chargées, ajouter `-Reprendre` à la commande de déploiement pour réappliquer les manifestes et refaire les vérifications. Le CronJob vérifie le portail le lundi à 8 h, heure du Maroc, pendant que le cluster local est en service.

[Support de soutenance PDF](docs/Fibre_Maroc_Soutenance.pdf) · [Support PowerPoint](docs/Fibre_Maroc_Soutenance.pptx)

## Audit de la fibre au Maroc

Le classeur ANRT fourni avec ce dossier contient 83 trimestres du T1 2006 au T3 2026. L’indicateur K mesure le parc FTTH en abonnements. D mesure le parc ADSL national en milliers. Le fichier normalisé exprime les deux séries en abonnements. En mars 2026, K vaut 1 495 409 et D vaut 1 400 avant conversion, en accord avec les ordres de grandeur de l’observatoire.

Les 39 premières valeurs FTTH portent la mention NA. Les 44 trimestres suivants, du T4 2015 au T3 2026, contiennent les deux séries. Le calendrier est complet et unique. Les valeurs ADSL conservent la précision du classeur après conversion.

## Rejeu à un trimestre

La fenêtre initiale comprend 24 trimestres. On ajoute ensuite chaque trimestre observé et on réestime le modèle avant la prévision suivante. Les 16 premières prévisions servent à la comparaison de validation (T4 2021 au T3 2025). Les quatre dernières constituent le test final (T4 2025 au T3 2026). Les trois méthodes utilisent le même calendrier.

| Erreur absolue moyenne en abonnements | Validation | Test |
|---|---:|---:|
| Dernier parc connu | 60 232 | 87 958 |
| Prolongement de la variation absolue moyenne sur quatre trimestres | 15 943 | 19 072 |
| Régression Ridge | 15 648 | 24 514 |

Ridge prédit la variation du prochain trimestre à partir de la dernière variation FTTH, du gain moyen sur quatre trimestres et de la dernière variation ADSL. La standardisation est ajustée à chaque entraînement. Le coefficient de régularisation est fixé à 1.

La tendance sur quatre trimestres constitue une première référence opérationnelle. Sa prévision pour le T4 2026 est de 1 733 684 abonnements. Ridge prévoit 1 722 157 abonnements. Son léger gain de validation ne se retrouve pas sur les quatre trimestres finaux. La série courte et l’utilisation d’une seule édition du classeur limitent l’interprétation du test. Des révisions publiées après la date simulée peuvent figurer dans cet historique.

## Reproduire les résultats

Depuis la racine du projet, avec Python 3.11 et les versions de dépendances indiquées dans `resultats/resultats.json`, exécuter :

```sh
python audit.py data/parc_internet.xlsx --sortie resultats
```

Le fichier `observations.csv` contient les séries, `rejeu.csv` les prévisions individuelles, et `resultats.json` les scores, l’empreinte du classeur et les versions.

Source : ANRT, [Parc de l’Internet](https://data.gov.ma/data/fr/dataset/parc-de-l-internet-2006-2022), ressource Parc_Internet.xlsx sur data.gov.ma, licence ODbL selon la fiche du jeu de données.

## Application et pipeline

Installer les dépendances à la racine du projet avec Python 3.11 et Node.js 24.

```powershell
python -m pip install -r requirements.txt -r requirements-pipeline.txt
$env:DVC_SITE_CACHE_DIR = Join-Path (Get-Location) '.dvc/site-cache'
python -m dvc repro
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
python -m unittest discover -s tests -v
python -m uvicorn app:app --port 8000
```

Ouvrir `http://127.0.0.1:8000`. Le tableau de bord utilise le point d’accès `/api/v1/observatoire`. La documentation OpenAPI est accessible sous `/docs`. Les sondes se trouvent sous `/ready` et `/live`. L’archive contient aussi l’interface déjà compilée.

DVC identifie le classeur par empreinte et enchaîne la préparation et l’évaluation. Le fichier `params.yaml` fixe la durée des fenêtres et les paramètres du modèle. Le rejeu utilise les données de l’édition courante du classeur avec un ordre temporel strict. La fenêtre récente participe à la décision de promotion. L’erreur de la méthode sélectionnée sur cette fenêtre doit donc être lue comme un résultat rétrospectif. Les prévisions archivées avant les prochaines publications fourniront des mesures prospectives.

## Publication et suivi MLflow

```powershell
python pipeline.py refresh --seed seed.json
python pipeline.py refresh --input .\nouveau-classeur.xlsx --seed seed.json
```

La première commande récupère le dernier XLSX actif depuis l’API du catalogue. La seconde traite un fichier local, y compris si le portail est inaccessible. Un trimestre plus récent déclenche un rejeu, une comparaison des méthodes puis une publication atomique. DVC versionne le classeur brut dans le volume des publications. Chaque édition conserve les scores et les prévisions déjà émises. Lorsqu’une observation est disponible, le tableau de bord affiche l’écart de la prévision archivée. Une révision du trimestre courant conserve la publication existante jusqu’à l’arrivée d’un nouveau trimestre. L’API peut démarrer avec l’édition embarquée dans `seed.json`.

Le registre est activé par la variable `MLFLOW_TRACKING_URI`. Une configuration locale avec PostgreSQL est fournie dans `deploy/compose.mlflow.yaml`. En présence d’un serveur accessible, le pipeline enregistre les paramètres, les erreurs, le rejeu et la méthode retenue, puis met à jour l’alias `champion`. Pour vérifier le registre dans un environnement autonome, on a utilisé une base SQLite temporaire. Les images livrées sont configurées pour le serveur MLflow avec PostgreSQL ou pour une URI de suivi fournie par le déploiement.

```powershell
docker compose -f deploy/compose.mlflow.yaml up -d --build
$env:MLFLOW_TRACKING_URI = 'http://127.0.0.1:5000'
python pipeline.py refresh --input data/parc_internet.xlsx --state state-mlflow
```

Définir `FIBRE_POSTGRES_PASSWORD` dans l’environnement avant la commande Compose. L’exécution ci-dessus publie l’édition initiale dans un dossier de démonstration du registre.

## Déploiement de démonstration sur kind

Une fois Docker Desktop démarré, ouvrir PowerShell dans le dossier du projet et lancer la commande suivante. Le script construit les images, déploie l’API, initialise MLflow avec PostgreSQL et teste l’alias `champion`, le job ANRT et le retour arrière. Il affiche l’adresse du tableau de bord après les vérifications.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deployer.ps1
```

Si le cluster existe et que les images ont déjà été importées, ajouter `-Reprendre` à la commande pour réappliquer les manifestes et relancer les vérifications.

Le script réutilise le cluster `kind-fibre-maroc` s’il existe et crée un mot de passe PostgreSQL dans un Secret au premier démarrage. Il exporte les images pour la plateforme du moteur Docker local avant de charger l’archive dans kind. Cette procédure contourne l’erreur d’import `content digest … not found` liée au magasin d’images containerd. Les volumes de données et d’artefacts restent dans le cluster. Le job d’initialisation enregistre le modèle de départ à partir du classeur livré, et le job ANRT interroge ensuite le portail. [Documentation kind](https://kind.sigs.k8s.io/docs/user/known-issues/#unable-to-kind-load-docker-images)

Pour un déploiement manuel de l’API et du CronJob, utiliser les commandes suivantes.

```powershell
$platform = docker version --format '{{.Server.Os}}/{{.Server.Arch}}'
docker buildx build --load --platform $platform --provenance=false --sbom=false --target serving -t fibre-maroc-api:1.0.0 .
docker buildx build --load --platform $platform --provenance=false --sbom=false --target pipeline -t fibre-maroc-pipeline:1.0.0 .
kind create cluster --name fibre-maroc
$imageArchive = Join-Path $env:TEMP 'fibre-images.tar'
docker image save --platform $platform --output $imageArchive fibre-maroc-api:1.0.0 fibre-maroc-pipeline:1.0.0
kind load image-archive $imageArchive --name fibre-maroc
kubectl apply -f deploy/kubernetes.yaml
kubectl -n fibre-maroc rollout status deployment/fibre-api
kubectl -n fibre-maroc port-forward service/fibre-api 8000:80
```

Le manifeste cible un cluster kind à un nœud. Deux réplicas API lisent le volume de publications en lecture seule. Le CronJob interroge le catalogue chaque lundi à 8 h, heure du Maroc. Pour déclencher un passage manuel, créer un Job depuis le CronJob avec `kubectl -n fibre-maroc create job --from=cronjob/actualisation-anrt actualisation-manuelle`. Pour suivre le Job, utiliser `kubectl -n fibre-maroc logs job/actualisation-manuelle`. Le suivi MLflow dans Kubernetes utilise le Secret `fibre-mlflow`, clé `tracking-uri`, et une adresse joignable depuis les Pods.

Le workflow GitHub Actions exécute le pipeline DVC et les tests, compile React, construit les images et vérifie un déploiement et un rollback sur kind. La configuration livre un service interne et une démonstration via port-forward.
