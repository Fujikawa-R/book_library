from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from library import slack


def _response(json_data):
    res = mock.Mock()
    res.json.return_value = json_data
    res.raise_for_status.return_value = None
    return res


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class GetSlackIdByEmailTests(SimpleTestCase):
    @mock.patch("library.slack.requests.get")
    def test_found(self, get):
        get.return_value = _response({"ok": True, "user": {"id": "U123", "deleted": False}})
        self.assertEqual(slack.get_slack_id_by_email("a@morijyobi.ac.jp"), "U123")
        _, kwargs = get.call_args
        self.assertEqual(kwargs["params"], {"email": "a@morijyobi.ac.jp"})
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer xoxb-test")

    @mock.patch("library.slack.requests.get")
    def test_not_found(self, get):
        get.return_value = _response({"ok": False, "error": "users_not_found"})
        with self.assertRaises(slack.SlackUserNotFound):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")

    @mock.patch("library.slack.requests.get")
    def test_deleted_user_is_not_found(self, get):
        get.return_value = _response({"ok": True, "user": {"id": "U1", "deleted": True}})
        with self.assertRaises(slack.SlackUserNotFound):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")

    @mock.patch("library.slack.requests.get")
    def test_api_error(self, get):
        get.return_value = _response({"ok": False, "error": "invalid_auth"})
        with self.assertRaises(slack.SlackError) as cm:
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")
        self.assertNotIsInstance(cm.exception, slack.SlackUserNotFound)

    @mock.patch("library.slack.requests.get", side_effect=requests.Timeout)
    def test_network_error(self, get):
        with self.assertRaises(slack.SlackError):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")
