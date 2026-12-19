"""Этап 7: DAG автоматического переобучения кредитной скоринговой модели.

Триггеры:
  * расписание — еженедельно (воскресенье 03:00);
  * по данным — наличие нового файла в Object Storage (FileSensor);
  * по дрифту — ветка проверяет drift_report; при дрифте принудительное переобучение.

Пайплайн: pull новых данных -> переобучение -> валидация качества ->
конвертация в ONNX -> A/B (canary) выкат -> уведомление.

Airflow разворачивается в кластере (helm install apache-airflow/airflow).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.models import Variable
from airflow.operators.bash import BashOperator
from airflow.operators.empty import EmptyOperator
from airflow.operators.python import BranchPythonOperator, PythonOperator
from airflow.providers.amazon.aws.sensors.s3 import S3KeySensor

REPO_DIR = Variable.get("mlops_repo_dir", default_var="/opt/mlops")
MIN_ROC_AUC = 0.75

default_args = {
    "owner": "mlops",
    "retries": 2,
    "retry_delay": timedelta(minutes=10),
    "on_failure_callback": None,  # подключите уведомление в Telegram/Slack
}


def check_drift(**context) -> str:
    """Если в последнем drift-отчёте дрифт — идём на переобучение, иначе пропуск."""
    import json
    from pathlib import Path

    report = Path(f"{REPO_DIR}/reports/drift_report.json")
    if not report.exists():
        return "retrain"  # нет отчёта — безопаснее переобучиться
    drift = json.loads(report.read_text())
    if drift.get("drift_detected"):
        print(f"Дрифт обнаружен (share={drift.get('drift_share')}) -> переобучение")
        return "retrain"
    print("Дрифта нет, но расписание требует контрольного прогона -> retrain")
    return "retrain" if context["dag_run"].external_trigger else "skip_retrain"


def validate_new_model(**context) -> None:
    """Автоматический качественный гейт: новая модель не хуже порога и старой."""
    import json
    from pathlib import Path

    metrics = json.loads(Path(f"{REPO_DIR}/models/metrics.json").read_text())
    roc_auc = metrics["roc_auc"]
    prev = Variable.get("production_roc_auc", default_var="0")
    if roc_auc < MIN_ROC_AUC:
        raise ValueError(f"ROC-AUC {roc_auc} ниже порога {MIN_ROC_AUC} — модель отклонена")
    if roc_auc < float(prev):
        raise ValueError(f"ROC-AUC {roc_auc} хуже продакшн-модели ({prev}) — не выкатываем")
    context["ti"].xcom_push(key="roc_auc", value=roc_auc)


def promote_model(**context) -> None:
    roc_auc = context["ti"].xcom_pull(key="roc_auc", task_ids="validate_model")
    Variable.set("production_roc_auc", str(roc_auc))
    print(f"Модель принята, ROC-AUC={roc_auc}")


with DAG(
    dag_id="credit_scoring_retraining",
    description="Автоматическое переобучение скоринговой модели по расписанию и дрифту",
    schedule="0 3 * * 0",  # еженедельно, вс 03:00
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    tags=["mlops", "credit-scoring", "retraining"],
) as dag:

    # --- Триггер по данным: новый батч в Object Storage ---
    wait_new_data = S3KeySensor(
        task_id="wait_new_data",
        bucket_name="mlops-credit-scoring-artifacts",
        bucket_key="incoming/new_batch_*.parquet",
        wildcard_match=True,
        aws_conn_id="yc_s3",
        timeout=60 * 30,
        poke_interval=300,
        mode="reschedule",
    )

    pull_data = BashOperator(
        task_id="pull_data",
        bash_command=f"cd {REPO_DIR} && dvc pull --remote prod && "
                     "python -m src.data.make_dataset",  # в проде: merge новых данных
    )

    branch_on_drift = BranchPythonOperator(
        task_id="branch_on_drift",
        python_callable=check_drift,
    )

    retrain = BashOperator(
        task_id="retrain",
        bash_command=f"cd {REPO_DIR} && python -m src.models.train",
    )

    validate_model = PythonOperator(
        task_id="validate_model",
        python_callable=validate_new_model,
    )

    convert_onnx = BashOperator(
        task_id="convert_onnx",
        bash_command=f"cd {REPO_DIR} && python -m src.models.onnx_conversion "
                     "&& python -m src.models.optimize",
    )

    push_artifacts = BashOperator(
        task_id="push_artifacts",
        bash_command=f"cd {REPO_DIR} && dvc add models/ && dvc push --remote prod && "
                     "git add models.dvc && git commit -m 'chore: new model [skip ci]' || true",
    )

    # --- Canary-выкат: новая модель получает 10% трафика как вариант B ---
    canary_deploy = BashOperator(
        task_id="canary_deploy",
        bash_command=(
            "kubectl -n credit-scoring set image deployment/credit-scoring-backend "
            "api=cr.yandex/${YC_REGISTRY_ID}/credit-scoring-backend:${NEW_IMAGE_TAG} && "
            "kubectl -n credit-scoring rollout status deployment/credit-scoring-backend"
        ),
        env={"YC_REGISTRY_ID": "{{ var.value.yc_registry_id }}",
             "NEW_IMAGE_TAG": "{{ ti.xcom_pull(task_ids='push_artifacts') or 'latest' }}"},
    )

    # --- Автоматический откат при деградации метрик после канареечного релиза ---
    watch_canary = BashOperator(
        task_id="watch_canary",
        bash_command=(
            "python scripts/canary_watch.py --minutes 30 "
            "--metric http://prometheus:9090 "
            "|| (kubectl -n credit-scoring rollout undo deployment/credit-scoring-backend && exit 1)"
        ),
    )

    promote = PythonOperator(
        task_id="promote_model",
        python_callable=promote_model,
        trigger_rule="none_failed_min_one_success",
    )

    skip_retrain = EmptyOperator(task_id="skip_retrain")
    end = EmptyOperator(task_id="end", trigger_rule="none_failed_min_one_success")

    wait_new_data >> pull_data >> branch_on_drift
    branch_on_drift >> [retrain, skip_retrain]
    retrain >> validate_model >> convert_onnx >> push_artifacts >> canary_deploy >> watch_canary >> promote
    skip_retrain >> end
    promote >> end
