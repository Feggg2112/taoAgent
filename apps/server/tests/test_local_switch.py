"""仅用独立测试库验证本机身份切换。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import Client, override_settings

from tao.audit.models import AuditLog
from tao.common.ids import encode_id
from tests.test_accounts_session import RealDbTestCase, make_user

PATH = "/api/local/accounts"
HOST = "127.0.0.1:5181"


@override_settings(ROOT_URLCONF="tao.local_urls", TAO_PUBLIC_URL=f"http://{HOST}")
class SwitchTests(RealDbTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.grant = Path(temp.name) / "browser"
        self.enterContext(override_settings(TAO_LOCAL_GRANT=str(self.grant)))
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        self.admin = make_user("localadmin", role="admin")
        self.member = make_user("member")
        self.disabled = make_user("disabled", is_active=False)

    def pair(self):
        data = self.client.get("/api/local/device").json()
        self.assertFalse(data["allowed"])
        self.grant.write_text(data["code"])
        self.assertTrue(self.client.get("/api/local/device").json()["allowed"])

    def authenticate(self, user):
        session = self.client.session
        session.update({"user_id": str(user.id), "session_epoch": user.session_epoch})
        session.save()

    def switch(self, target):
        session = self.client.get("/api/v1/session").json()
        return self.client.post(
            PATH,
            {
                "current": (session["user"] or {}).get("id", ""),
                "target": encode_id("user", target.id),
            },
            HTTP_X_CSRF_TOKEN=session["csrf_token"],
        )

    @override_settings(ROOT_URLCONF="tao.urls")
    def test_public_service(self):
        self.authenticate(self.admin)
        self.assertEqual(self.client.get(PATH).status_code, 404)
        self.assertEqual(self.switch(self.member).status_code, 404)

    def test_boundaries(self):
        self.assertEqual(self.client.get(PATH).status_code, 403)
        self.authenticate(self.member)
        self.assertEqual(self.client.get(PATH).status_code, 403)
        self.assertEqual(self.switch(self.admin).status_code, 403)
        self.authenticate(self.admin)
        self.assertEqual(self.client.get(PATH).status_code, 403)
        self.pair()
        for headers in (
            {"REMOTE_ADDR": "10.1.1.1"},
            {"HTTP_X_FORWARDED_FOR": "127.0.0.1"},
            {"HTTP_HOST": "localhost"},
            {"HTTP_ORIGIN": "http://evil.test"},
        ):
            self.assertEqual(self.client.get(PATH, **headers).status_code, 404)
        self.assertEqual(self.client.post(PATH).status_code, 403)
        self.assertEqual(self.switch(self.disabled).status_code, 403)

    def test_round_trip(self):
        self.authenticate(self.admin)
        self.pair()
        self.assertEqual(self.client.head(PATH).status_code, 204)
        roster = self.client.get(PATH).json()
        self.assertEqual(roster["current"], self.client.get("/api/v1/session").json()["user"]["id"])
        self.assertIn(roster["current"], [u["id"] for u in roster["users"]])
        self.assertEqual(len(roster["users"]), 3)
        self.assertEqual(
            set(roster["users"][0]), {"id", "login_name", "display_name", "role", "is_active"}
        )
        old = self.client.session.session_key
        self.assertEqual(self.switch(self.member).status_code, 204)
        self.assertNotEqual(old, self.client.session.session_key)
        self.assertEqual(self.client.session["user_id"], str(self.member.id))
        self.assertEqual(self.client.get(PATH).json()["start"], encode_id("user", self.admin.id))
        self.assertEqual(self.switch(make_user("second", role="admin")).status_code, 204)
        self.assertEqual(self.switch(self.admin).status_code, 204)
        self.assertNotIn("local_start", self.client.session)
        self.assertEqual(
            AuditLog.objects.filter(action="account.local_switch", actor_kind="system").count(), 3
        )

    def test_anonymous_and_member(self):
        self.pair()
        self.assertEqual(self.client.get(PATH).json()["current"], "")
        self.assertEqual(self.switch(self.member).status_code, 204)
        self.assertEqual(self.switch(self.admin).status_code, 204)
        self.grant.unlink()
        self.assertEqual(self.switch(self.member).status_code, 403)

    def test_device_binding(self):
        self.pair()
        other = Client(HTTP_HOST=HOST)
        other.cookies["tao_local_browser"] = self.grant.read_text()
        self.assertEqual(other.get(PATH).status_code, 403)
        os.utime(self.grant, (1, 1))
        self.assertEqual(self.client.get(PATH).status_code, 403)

    def test_stale_session(self):
        self.pair()
        self.authenticate(self.member)
        self.member.session_epoch += 1
        self.member.save(update_fields=["session_epoch"])
        self.assertEqual(self.switch(self.admin).status_code, 403)
