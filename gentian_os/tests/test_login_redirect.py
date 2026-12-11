# Copyright 2026 Gentian Authors. Licensed under LGPL-3.0.

import json
import os
import re
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlparse

from odoo.tests import HttpCase, tagged

from .test_oauth_code import ENV

AUTH_ENDPOINT = "https://id.example.test/auth/realms/team/protocol/openid-connect/auth"


@tagged("post_install", "-at_install")
class TestLoginRedirect(HttpCase):
    """Without a session, Odoo opened outside the desktop goes to Keycloak too,
    not to Odoo's sign-in form."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["auth.oauth.provider"].search([("name", "=", "Keycloak")]).write({"enabled": False})
        cls.provider = cls.env["auth.oauth.provider"].create({
            "name": "Keycloak",
            "client_id": "odoo-cb",
            "enabled": True,
            "auth_endpoint": AUTH_ENDPOINT,
            "validation_endpoint": "http://keycloak.internal:8080/auth/realms/team/protocol/openid-connect/userinfo",
            "scope": "openid profile email",
            "body": "Keycloak",
        })
        cls.user = cls.env["res.users"].create({
            "name": "Person",
            "login": "person@example.test",
            "password": "person-password-1",
            "group_ids": [(6, 0, [cls.env.ref("base.group_user").id])],
        })

    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, ENV)
        env.start()
        self.addCleanup(env.stop)

    def _to_keycloak(self, res):
        self.assertIn(res.status_code, (302, 303), res.text[:300])
        link = urlparse(res.headers["Location"])
        self.assertEqual(link._replace(query="").geturl(), AUTH_ENDPOINT)
        return {k: v[0] for k, v in parse_qs(link.query).items()}

    def test_a_deep_link_without_a_session_goes_to_keycloak(self):
        res = self.url_open("/odoo/action-base.action_res_users", allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        login = urlparse(res.headers["Location"])
        self.assertEqual(login.path, "/web/login")
        # The module makes the Location absolute (https); follow its path.
        params = self._to_keycloak(self.url_open(login.path + "?" + login.query, allow_redirects=False))
        # The target survives the trip: Odoo opens it after the sign-in.
        state = json.loads(params["state"])
        self.assertIn("action-base.action_res_users", state["r"])

    def test_login_with_a_redirect_goes_to_keycloak(self):
        res = self.url_open("/web/login?redirect=" + quote("/odoo?"), allow_redirects=False)
        self._to_keycloak(res)

    def test_login_opened_directly_keeps_the_form(self):
        res = self.url_open("/web/login", allow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn('name="password"', res.text)

    def test_a_failed_sign_in_shows_the_error(self):
        res = self.url_open("/web/login?oauth_error=2&redirect=" + quote("/odoo"), allow_redirects=False)
        self.assertEqual(res.status_code, 200)

    def test_a_signed_in_person_is_not_sent_away(self):
        self.authenticate("person@example.test", "person-password-1")
        res = self.url_open("/web/login?redirect=" + quote("/odoo"), allow_redirects=False)
        location = res.headers.get("Location", "")
        self.assertFalse(location.startswith("https://id.example.test"), location)

    def test_the_password_form_still_signs_in(self):
        form = self.url_open("/web/login", allow_redirects=False)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', form.text).group(1)
        res = self.url_open("/web/login", data={
            "login": "person@example.test",
            "password": "person-password-1",
            "redirect": "/odoo",
            "csrf_token": csrf,
        }, allow_redirects=False)
        self.assertIn(res.status_code, (302, 303), res.text[:300])
        self.assertFalse(res.headers["Location"].startswith("https://id.example.test"))
        self.assertEqual(self.url_open("/odoo", allow_redirects=False).status_code, 200)
