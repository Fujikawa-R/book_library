"""Slack API との通信をまとめたモジュール。

Bot Token に必要なスコープ:
    - users:read
    - users:read.email   (users.lookupByEmail に必須)
    - chat:write         (chat.postMessage で DM を送るのに必須)
"""
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

SLACK_API_BASE = "https://slack.com/api"
TIMEOUT_SECONDS = 5


class SlackError(Exception):
    """Slack との通信に失敗した（トークン不正・ネットワーク障害など）。"""


class SlackUserNotFound(SlackError):
    """そのメールアドレスのユーザーがワークスペースにいない。"""


def is_configured():
    """Bot Token が設定されているか。"""
    return bool(getattr(settings, "SLACK_BOT_TOKEN", ""))


def _call(method, params=None, json=None):
    """Slack Web API を呼び出し、レスポンスの JSON を返す。json を渡すと POST、なければ GET。"""
    headers = {"Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}"}
    try:
        if json is not None:
            res = requests.post(
                f"{SLACK_API_BASE}/{method}",
                headers={**headers, "Content-Type": "application/json; charset=utf-8"},
                json=json,
                timeout=TIMEOUT_SECONDS,
            )
        else:
            res = requests.get(
                f"{SLACK_API_BASE}/{method}",
                headers=headers,
                params=params,
                timeout=TIMEOUT_SECONDS,
            )
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, ValueError) as e:
        raise SlackError(f"Slack API {method} の呼び出しに失敗しました: {e}") from e
    return data


def get_slack_id_by_email(email):
    """メールアドレスから Slack のユーザーID（例: U012ABCDEF）を返す。

    見つからなければ SlackUserNotFound、それ以外の失敗は SlackError を投げる。
    """
    data = _call("users.lookupByEmail", {"email": email})

    if not data.get("ok"):
        error = data.get("error", "unknown_error")
        if error == "users_not_found":
            raise SlackUserNotFound(email)
        logger.error("users.lookupByEmail failed: %s", error)
        raise SlackError(error)

    user = data["user"]
    # 退会済み・Bot は通知先にできないので「いない」扱い
    if user.get("deleted") or user.get("is_bot"):
        raise SlackUserNotFound(email)
    return user["id"]


def send_dm(slack_id, text):
    """Slack ユーザーに Bot から DM を送る。失敗したら SlackError を投げる。"""
    data = _call("chat.postMessage", json={"channel": slack_id, "text": text})
    if not data.get("ok"):
        error = data.get("error", "unknown_error")
        logger.error("chat.postMessage failed: %s", error)
        raise SlackError(error)
