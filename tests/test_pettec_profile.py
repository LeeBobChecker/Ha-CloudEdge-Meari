"""Offline regressions for the PetTec (Snoop Cube) app profile and its key fallback."""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from debug_tools.bootstrap import _bootstrap_integration_modules

MODULES = _bootstrap_integration_modules()
API = MODULES["api"]
CONST = MODULES["const"]

SNOOP_PAIR = (API.SNOOPCUBE_CA_KEY, API.SNOOPCUBE_CA_SECRET)
SDK_PAIR = (API.DEFAULT_CA_KEY, API.DEFAULT_CA_SECRET)


def client(profile: str) -> object:
    """A client for *profile* whose network steps are mocked out."""
    api = API.MeariApiClient("user@example.invalid", "secret", "DE", "49", profile)
    for step in ("_redirect", "_do_login", "_get_iot_config", "_get_devices"):
        setattr(api, step, Mock())
    return api


def key_in_redirect(api: object) -> list[str]:
    """Record the X-Ca-Key each redirect attempt would have sent."""
    sent: list[str] = []
    original = api._redirect.side_effect

    def redirect() -> None:
        sent.append(api._ca_headers("/ppstrongs/redirect")["X-Ca-Key"])
        if original is not None:
            outcome = original()
            if isinstance(outcome, BaseException):
                raise outcome

    api._redirect.side_effect = redirect
    return sent


class PetTecProfileTests(unittest.TestCase):
    def test_profile_is_selectable(self):
        self.assertIn("pettec", API.APP_PROFILE_CONFIG)
        self.assertIn("pettec", CONST.APP_PROFILES)
        self.assertEqual(CONST.APP_PROFILE_NAMES["pettec"], "PetTec (Snoop Cube)")
        # Every selectable profile must have a wire identity.
        self.assertEqual(set(CONST.APP_PROFILES), set(API.APP_PROFILE_CONFIG))

    def test_profile_carries_the_snoop_cube_identity(self):
        cfg = API.APP_PROFILE_CONFIG["pettec"]
        self.assertEqual(cfg.source_app, "11")
        self.assertEqual(cfg.partner_id, "11")
        self.assertEqual((cfg.app_ver, cfg.app_ver_code), ("5.10.1", "510"))
        self.assertFalse(cfg.encrypted_login)
        self.assertEqual(cfg.ca_credentials, (SNOOP_PAIR, SDK_PAIR))

    def test_login_signs_with_the_snoop_cube_key_first(self):
        api = client("pettec")
        sent = key_in_redirect(api)
        api.login()
        self.assertEqual(sent, [API.SNOOPCUBE_CA_KEY])
        api._do_login.assert_called_once()

    def test_rejected_key_falls_back_to_the_sdk_pair_and_sticks(self):
        api = client("pettec")
        api._redirect.side_effect = iter([RuntimeError("Redirect failed"), None, None]).__next__
        sent = key_in_redirect(api)
        api.login()
        self.assertEqual(sent, [API.SNOOPCUBE_CA_KEY, API.DEFAULT_CA_KEY])
        self.assertEqual(api._ca_index, 1)
        api._do_login.assert_called_once()
        # The next login starts with the pair that worked.
        api.login()
        self.assertEqual(sent[-1], API.DEFAULT_CA_KEY)
        self.assertEqual(len(sent), 3)

    def test_when_every_pair_fails_the_last_error_is_raised(self):
        api = client("pettec")
        api._select_profile("pettec")
        api._legacy_login = False  # a multi-pair profile without the legacy login
        api._redirect.side_effect = RuntimeError("Redirect failed")
        with self.assertRaises(RuntimeError):
            api._redirect_with_key_fallback()
        self.assertEqual(api._redirect.call_count, 2)
        self.assertEqual(api._ca_index, 0)

    def test_pettec_logs_in_on_the_redirect_host_when_every_redirect_fails(self):
        api = client("pettec")
        api._redirect.side_effect = RuntimeError("Redirect failed")
        api.login()
        self.assertEqual(api._redirect.call_count, 2)
        self.assertEqual(api.api_server, API.REDIRECT_URL)
        self.assertEqual(api._ca_index, 0)
        api._do_login.assert_called_once()

    def test_single_pair_profiles_keep_their_behaviour(self):
        api = client("cloudedge")
        sent = key_in_redirect(api)
        api.login()
        self.assertEqual(sent, [API.DEFAULT_CA_KEY])

        api = client("cloudedge")
        api._redirect.side_effect = RuntimeError("Redirect failed")
        with self.assertRaises(RuntimeError):
            api.login()
        self.assertEqual(api._redirect.call_count, 1)

    def test_logged_in_requests_still_sign_with_the_user_token(self):
        api = client("pettec")
        api.user_token = "token-123"
        headers = api._ca_headers("/v2/app/config/pf/init")
        self.assertEqual(headers["X-Ca-Key"], "token-123")


def answer(code: str, msg: str = "", result: dict | None = None) -> Mock:
    """A login HTTP response carrying *code*."""
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"resultCode": code, "resultMsg": msg, "result": result or {}}
    return response


OK_RESULT = {
    "userID": 42,
    "userToken": "token-abc",
    "clientId": "client-1",
    "imageUrl": "https://apis-eu-frankfurt.cloudedge360.com/avatar/42.png",
}


def login_client(profile: str, *responses: Mock) -> object:
    """A client after a successful redirect, whose login POSTs return *responses*."""
    api = API.MeariApiClient("cat@example.invalid", "pw", "DE", "49", profile)
    api._select_profile(profile)
    api.api_server = "https://apis-redirected.example"
    api._apply_login_iot_config = Mock()
    api._http_post = Mock(side_effect=list(responses))
    return api


class LegacyLoginTests(unittest.TestCase):
    def test_pettec_first_sends_the_snoop_cube_login(self):
        api = login_client("pettec", answer("1001", result=OK_RESULT))
        api._do_login()
        url, kwargs = api._http_post.call_args.args[0], api._http_post.call_args.kwargs
        self.assertEqual(url, API.REDIRECT_URL + "/meari/app/login")
        body = kwargs["data"]
        self.assertEqual(body["userAccount"], "cat@example.invalid")
        self.assertEqual(body["iotType"], "3")
        self.assertEqual(body["sourceApp"], "11")
        self.assertNotIn("localTime", body)
        self.assertEqual(kwargs["headers"]["X-Ca-Key"], API.SNOOPCUBE_CA_KEY)
        self.assertNotIn("+", kwargs["headers"]["X-Ca-Sign"])
        self.assertNotIn("/", kwargs["headers"]["X-Ca-Sign"])
        self.assertEqual(api.user_token, "token-abc")
        self.assertEqual(api.api_server, "https://apis-eu-frankfurt.cloudedge360.com")

    def test_rejected_legacy_login_falls_back_to_the_standard_login(self):
        api = login_client("pettec", answer("1004", "nope"), answer("1001", result=OK_RESULT))
        with self.assertLogs(API._LOGGER, "WARNING") as logs:
            api._do_login()
        self.assertIn("1004", "\n".join(logs.output))
        standard = api._http_post.call_args_list[1]
        self.assertEqual(standard.args[0], "https://apis-redirected.example/meari/app/login")
        self.assertEqual(standard.kwargs["data"]["iotType"], "4")
        self.assertNotEqual(standard.kwargs["data"]["userAccount"], "cat@example.invalid")
        # The standard login keeps the redirect's API host.
        self.assertEqual(api.api_server, "https://apis-redirected.example")
        self.assertEqual(api.user_token, "token-abc")

    def test_both_logins_rejected_raises_with_the_last_code(self):
        api = login_client("pettec", answer("1004", "a"), answer("1005", "b"))
        with self.assertLogs(API._LOGGER, "WARNING"):
            with self.assertRaises(PermissionError) as ctx:
                api._do_login()
        self.assertIn("1005", str(ctx.exception))
        self.assertEqual(api._http_post.call_count, 2)

    def test_legacy_http_error_moves_on_to_the_standard_login(self):
        broken = Mock()
        broken.raise_for_status.side_effect = API.requests.HTTPError("403")
        api = login_client("pettec", broken, answer("1001", result=OK_RESULT))
        with self.assertLogs(API._LOGGER, "WARNING"):
            api._do_login()
        self.assertEqual(api._http_post.call_count, 2)

    def test_other_profiles_send_only_the_standard_login(self):
        api = login_client("cloudedge", answer("1004", "nope"))
        with self.assertRaises(PermissionError):
            api._do_login()
        self.assertEqual(api._http_post.call_count, 1)
        self.assertEqual(api._http_post.call_args.kwargs["data"]["iotType"], "4")


if __name__ == "__main__":
    unittest.main()
