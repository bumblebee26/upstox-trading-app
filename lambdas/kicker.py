"""AWS Lambda that starts a GitHub workflow at the scheduled time (EventBridge Scheduler calls it).

GitHub's own cron can run hours late, so time-critical runs start here; the workflows' cron stays as a backup.
Event: {"workflow": "trading-session.yml", "inputs": {"phase": "morning"}}
"""
import json
import logging
import time
from datetime import datetime, timedelta, timezone

from core import http, ssm
from trader import telegram

log = logging.getLogger("upx")
log.setLevel(logging.INFO)

REPO = "bumblebee26/upstox-trading-app"
TOKEN_PARAM = "/upx/github-dispatch-token"
WORKFLOWS = {"trading-session.yml", "pools.yml", "shadows.yml", "nse.yml", "lakehouse.yml", "live.yml", "backfill.yml",
             "stories.yml", "lessons.yml"}


def _now():
    return datetime.now(timezone.utc)


def _started(workflow, headers):
    """True if GitHub shows a run of this workflow started by a dispatch in the last 3 minutes. GitHub sometimes
    answers a dispatch with HTTP 500 but starts the run anyway (15 Dec), so this is checked before alerting."""
    time.sleep(5)  # a dispatched run can take a few seconds to appear
    try:
        runs = json.loads(http.request("GET", f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/runs"
                                              "?event=workflow_dispatch&per_page=5", headers=headers, retries=1))
    except Exception:  # noqa: BLE001 - if the check fails, alert as before
        log.exception("could not list runs")
        return False
    since = _now() - timedelta(minutes=3)
    return any(datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) >= since
               for r in runs.get("workflow_runs", []))


def handler(event, context):
    workflow, inputs = event.get("workflow"), event.get("inputs") or {}
    if workflow not in WORKFLOWS:
        raise ValueError(f"unknown workflow {workflow!r}")
    url = f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/dispatches"
    headers = {"Authorization": f"Bearer {ssm.get(TOKEN_PARAM)}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    try:
        http.request("POST", url, data=json.dumps({"ref": "main", "inputs": inputs}).encode(), log_url=url,
                     headers={**headers, "Content-Type": "application/json"})
    except Exception as err:  # noqa: BLE001 - any failure must reach the owner; the error is raised again
        if _started(workflow, headers):
            log.warning("dispatch of %s answered %s but the run started", workflow, err)
            return {"dispatched": workflow, "inputs": inputs, "after_error": str(err)[:200]}
        try:
            telegram.send(f"⚠️ The AWS kicker could not start {workflow} {inputs or ''}: {str(err)[:200]}. "
                          "Start it by hand from the Actions tab.")
        except Exception:  # noqa: BLE001 - the alert is best effort; the start failure below is what counts
            log.exception("Telegram alert failed")
        raise
    log.info("dispatched %s %s", workflow, inputs)
    return {"dispatched": workflow, "inputs": inputs}
