"""Slack API との通信をまとめたモジュール。

Bot Token に必要なスコープ:
    - users:read
    - users:read.email   (users.lookupByEmail に必須)
    - chat:write         (chat.postMessage で DM を送るのに必須)
"""
import logging
import time

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

SLACK_API_BASE = "https://slack.com/api"
TIMEOUT_SECONDS = 5

# 429発生時の最大再試行回数
MAX_RATE_LIMIT_RETRIES = 3


class SlackError(Exception):
    """Slack との通信に失敗した（トークン不正・ネットワーク障害など）。"""


class SlackUserNotFound(SlackError):
    """そのメールアドレスのユーザーがワークスペースにいない。"""

class SlackRateLimited(SlackError):
    """Slack APIのレート制限に達した。"""

    def __init__(self, retry_after):
        self.retry_after = retry_after

        super().__init__(
            f"Slack APIのレート制限に達しました。"
            f"{retry_after}秒後に再試行してください。"
        )

def is_configured():
    """Bot Token が設定されているか。"""
    return bool(getattr(settings, "SLACK_BOT_TOKEN", ""))


def _call(method, params=None, json=None):
    """
    Slack Web APIを呼び出し、レスポンスのJSONを返す。

    HTTP 429の場合はRetry-Afterに従って待機し、再試行する。
    最大再試行回数を超えた場合はSlackRateLimitedを投げる。
    """

    headers = {
        "Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}"
    }

    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):

        try:
            if json is not None:
                res = requests.post(
                    f"{SLACK_API_BASE}/{method}",
                    headers={
                        **headers,
                        "Content-Type": "application/json; charset=utf-8"
                    },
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

            # HTTP 429：レート制限
            if res.status_code == 429:

                # 再試行までの待機秒数を取得
                retry_after = res.headers.get("Retry-After", "1")

                try:
                    retry_after = max(0, int(retry_after))
                except (ValueError, TypeError):
                    retry_after = 1

                # 最大再試行回数を超えた場合
                if attempt >= MAX_RATE_LIMIT_RETRIES:
                    logger.error(
                        "Slack API %s: 最大再試行回数に到達しました",
                        method
                    )
                    raise SlackRateLimited(retry_after)

                logger.warning(
                    "Slack API %s: HTTP 429。%s秒後に再試行します（%s/%s）",
                    method,
                    retry_after,
                    attempt + 1,
                    MAX_RATE_LIMIT_RETRIES
                )

                # Retry-Afterの秒数だけ待機
                time.sleep(retry_after)

                # 次のループで同じリクエストを再送
                continue

            res.raise_for_status()
            return res.json()

        except SlackRateLimited:
            raise

        except (requests.RequestException, ValueError) as e:
            raise SlackError(
                f"Slack API {method} の呼び出しに失敗しました: {e}"
            ) from e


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
