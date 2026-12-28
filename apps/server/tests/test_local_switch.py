"""仅用独立测试库验证本机身份切换。"""

from django.test import Client, override_settings

from tao.audit.models import AuditLog
from tao.common.ids import encode_id
from tests.test_accounts_session import RealDbTestCase, make_user

PATH = "/api/local/accounts"
HOST = "127.0.0.1:5181"


@override_settings(
    ROOT_URLCONF="tao.local_urls",
    TAO_PUBLIC_URL=f"http://{HOST}",
    TAO_ENV="local",
    TAO_DEVTOOLS=True,
)
class SwitchTests(RealDbTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
        self.admin = make_user("localadmin", role="admin")
        self.member = make_user("member")
        self.disabled = make_user("disabled", is_active=False)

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
        self.authenticate(self.admin)
        self.assertEqual(self.client.get(PATH).status_code, 200)
        for headers in (
            {"REMOTE_ADDR": "10.1.1.1"},
            {"HTTP_X_FORWARDED_FOR": "127.0.0.1"},
            {"HTTP_HOST": "localhost"},
            {"HTTP_SEC_FETCH_SITE": "cross-site"},
            {"HTTP_ORIGIN": "http://evil.test"},
        ):
            self.assertEqual(self.client.get(PATH, **headers).status_code, 404)
        self.assertEqual(self.client.post(PATH).status_code, 403)
        self.assertEqual(self.switch(self.disabled).status_code, 403)

    def test_round_trip(self):
        self.authenticate(self.admin)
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
        self.assertEqual(self.client.get(PATH).json()["current"], "")
        self.assertEqual(self.switch(self.member).status_code, 204)
        self.assertEqual(self.switch(self.admin).status_code, 204)

    def test_disabled_and_production(self):
        for options in ({"TAO_DEVTOOLS": False}, {"TAO_ENV": "production"}):
            with self.settings(**options):
                self.assertEqual(self.client.get(PATH).status_code, 404)
                self.assertEqual(self.switch(self.admin).status_code, 404)

    @override_settings(TAO_ENV="development", TAO_PUBLIC_URL="https://dev.example.test")
    def test_development_proxy(self):
        self.client = Client(
            enforce_csrf_checks=True,
            HTTP_HOST="dev.example.test",
            REMOTE_ADDR="10.0.0.2",
            HTTP_ORIGIN="https://dev.example.test",
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(self.client.get(PATH).json()["current"], "")
        self.assertEqual(self.client.post(PATH).status_code, 403)
        self.assertEqual(self.switch(self.disabled).status_code, 403)
        self.assertEqual(self.switch(self.admin).status_code, 204)
        self.assertEqual(self.client.get(PATH, HTTP_ORIGIN="https://evil.test").status_code, 404)

    def test_stale_session(self):
        self.authenticate(self.member)
        self.member.session_epoch += 1
        self.member.save(update_fields=["session_epoch"])
        self.assertEqual(self.switch(self.admin).status_code, 403)
