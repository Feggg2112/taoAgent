"""注册、登录、会话失效与身份检查。计数和并发都用真实的数据库连接。"""

import threading
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from uuid import uuid4

from django.contrib.sessions.models import Session
from django.db import OperationalError, connection, transaction
from django.test import Client, SimpleTestCase, TransactionTestCase

from tao.accounts import rules, service
from tao.accounts.models import UserAccount
from tao.audit.models import AuditLog
from tao.common.access import AccessContext
from tao.common.errors import Problem
from tao.common.passwords import hash_password, verify_password

API = "/api/v1"
PASSWORD = "Harbor2026x"
WRONG = "Harbor2026y"


def make_user(login_name: str, *, password: str = PASSWORD, **fields) -> UserAccount:
    """直接写入一个账号。"""
    fields.setdefault("display_name", login_name)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=hash_password(password), **fields
    )


def send(client: Client, method: str, path: str, body=None, addr: str = "10.0.0.1", **headers):
    """以代理写入的地址发出请求。"""
    return getattr(client, method)(
        API + path,
        **({"data": body} if body is not None else {}),
        content_type="application/json",
        headers={"X-Real-IP": addr, **headers},
    )


def login(client: Client, name: str, password: str = PASSWORD, addr: str = "10.0.0.1"):
    """登录。"""
    return send(client, "post", "/session", {"login_name": name, "password": password}, addr)


def in_threads(count: int, work) -> list:
    """同时开始执行，每个线程用自己的数据库连接。"""
    gate = threading.Barrier(count)

    def run(i):
        try:
            gate.wait(10)
            return work(i)
        finally:
            connection.close()

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


class RealDbTestCase(TransactionTestCase):
    """真实提交的用例。表映射都不归 Django 管理，自带的清理会漏掉它们，这里自己清空。"""

    def _fixture_teardown(self):
        super()._fixture_teardown()
        with connection.cursor() as cur:
            cur.execute(
                "SELECT string_agg(quote_ident(tablename), ', ') FROM pg_tables"
                " WHERE schemaname = 'public' AND tablename <> 'django_migrations'"
            )
            cur.execute(f"TRUNCATE {cur.fetchone()[0]} CASCADE")


class RuleTests(SimpleTestCase):
    """账号名和姓名的规则。"""

    def test_login_name(self):
        self.assertEqual(rules.check_login_name("LinXia_01"), "linxia_01")
        for bad in ("ab", "1abc", "_abc", "a" * 21, "林夏abc", "lin-xia", "lin xia", "linxia\n",
                    "\u212aelvin", ""):  # fmt: skip
            with self.assertRaises(Problem, msg=repr(bad)) as caught:
                rules.check_login_name(bad)
            self.assertEqual(caught.exception.details["errors"][0]["field"], "login_name")

    def test_display_name(self):
        self.assertEqual(rules.check_display_name("  林 夏 "), "林 夏")
        self.assertEqual(rules.check_display_name("林" * 20), "林" * 20)
        for bad in ("", "   ", "林" * 21, "林\0夏", "林\u202e夏", "林\u200b夏"):
            with self.assertRaises(Problem, msg=repr(bad)):
                rules.check_display_name(bad)


class RegisterTests(RealDbTestCase):
    """自行注册。"""

    def body(self, **changes):
        return {"login_name": "LinXia", "password": PASSWORD, "display_name": "林夏", **changes}

    def test_registers_as_member_and_logs_in(self):
        client = Client()
        made = send(client, "post", "/accounts", self.body())
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["user"]["login_name"], "linxia")
        self.assertEqual(made.json()["user"]["role"], "member")
        self.assertEqual(made["Cache-Control"], "no-store")
        now = send(client, "get", "/session").json()
        self.assertEqual(now["user"], made.json()["user"])

        account = UserAccount.objects.get()
        self.assertEqual((account.registered_via, account.is_active), ("self", True))
        self.assertTrue(account.password_hash.startswith("$argon2id$"))
        entry = AuditLog.objects.get()
        self.assertEqual((entry.action, entry.actor_id), ("account.register", account.id))
        self.assertNotIn(PASSWORD, str(entry.detail))

    def test_role_cannot_be_chosen(self):
        made = send(Client(), "post", "/accounts", self.body(role="admin"))
        self.assertEqual(made.status_code, 422)
        self.assertFalse(UserAccount.objects.exists())

    def test_name_taken_ignoring_case(self):
        make_user("linxia")
        made = send(Client(), "post", "/accounts", self.body(login_name="LINXIA"))
        self.assertEqual((made.status_code, made.json()["code"]), (409, "STATE_CONFLICT"))

    def test_weak_password_is_rejected_without_echo(self):
        for bad in ("short1", "password1", "onlyletters", "1234567890123"):
            made = send(Client(), "post", "/accounts", self.body(password=bad))
            self.assertEqual(made.status_code, 422)
            self.assertNotIn(bad, made.content.decode())

    def test_same_name_at_the_same_time_only_one_wins(self):
        names = ["linxia", "LinXia", "LINXIA", "linXIA"]
        codes = in_threads(
            4,
            lambda i: (
                send(
                    Client(), "post", "/accounts", self.body(login_name=names[i]), f"10.0.1.{i}"
                ).status_code
            ),
        )
        self.assertEqual(sorted(codes), [201, 409, 409, 409])
        self.assertEqual(UserAccount.objects.count(), 1)

    def test_ten_per_hour_counts_taken_names(self):
        make_user("linxia")
        for _ in range(10):
            self.assertEqual(send(Client(), "post", "/accounts", self.body()).status_code, 409)
        blocked = send(Client(), "post", "/accounts", self.body(login_name="another"))
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (429, "RATE_LIMITED"))
        self.assertGreater(int(blocked["Retry-After"]), 3000)
        self.assertFalse(UserAccount.objects.filter(login_name="another").exists())
        # 别的地址不受影响
        other = send(Client(), "post", "/accounts", self.body(login_name="another"), "10.0.0.2")
        self.assertEqual(other.status_code, 201)


class LoginTests(RealDbTestCase):
    """登录失败、限速和会话轮换。"""

    def setUp(self):
        self.user = make_user("linxia", display_name="林夏")

    def test_missing_account_and_wrong_password_look_the_same(self):
        def visible(response):
            body = response.json()
            body.pop("request_id")
            return response.status_code, body

        wrong = visible(login(Client(), "linxia", WRONG))
        self.assertEqual(wrong[1]["code"], "LOGIN_FAILED")
        for name in ("nobody", "not-a-name", "x", "林夏", "a\0b"):
            self.assertEqual(visible(login(Client(), name)), wrong, name)

    def test_missing_account_spends_one_password_check(self):
        for name in ("nobody", "not-a-name", "linxia"):
            with (
                mock.patch.object(service, "waste_time") as waste,
                mock.patch.object(service, "verify_password", return_value=False) as verify,
            ):
                login(Client(), name, WRONG)
            self.assertEqual(waste.call_count + verify.call_count, 1, name)

    def test_disabled_is_told_only_with_right_password(self):
        UserAccount.objects.update(is_active=False)
        self.assertEqual(login(Client(), "linxia", WRONG).json()["code"], "LOGIN_FAILED")
        told = login(Client(), "linxia")
        self.assertEqual((told.status_code, told.json()["code"]), (403, "ACCOUNT_DISABLED"))
        self.assertFalse(Session.objects.exists())

    def test_sixth_attempt_is_refused_even_with_right_password(self):
        for _ in range(5):
            self.assertEqual(login(Client(), "linxia", WRONG).status_code, 401)
        with mock.patch.object(service, "verify_password") as verify:
            blocked = login(Client(), "LinXia")
        verify.assert_not_called()
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (429, "RATE_LIMITED"))
        self.assertTrue(0 < int(blocked["Retry-After"]) <= 900)
        self.assertEqual(login(Client(), "linxia", addr="10.0.0.2").status_code, 200)

    def test_twenty_wrong_passwords_at_once_check_only_five(self):
        checked = []

        def counting(raw, digest):
            checked.append(1)
            return verify_password(raw, digest)

        with mock.patch.object(service, "verify_password", counting):
            codes = in_threads(20, lambda i: login(Client(), "linxia", WRONG).status_code)
        self.assertEqual(len(checked), 5)
        self.assertEqual((codes.count(401), codes.count(429)), (5, 15))

    def test_success_clears_the_counter(self):
        for _ in range(4):
            login(Client(), "linxia", WRONG)
        self.assertEqual(login(Client(), "linxia").status_code, 200)
        for _ in range(5):
            self.assertEqual(login(Client(), "linxia", WRONG).status_code, 401)

    def test_session_and_csrf_token_are_rotated(self):
        client = Client(enforce_csrf_checks=True)
        refused = login(client, "linxia")
        self.assertEqual((refused.status_code, refused.json()["code"]), (403, "FORBIDDEN"))

        first = send(client, "get", "/session").json()
        self.assertIsNone(first["user"])
        body = {"login_name": "linxia", "password": PASSWORD}
        done = send(client, "post", "/session", body, **{"X-CSRF-Token": first["csrf_token"]})
        self.assertEqual(done.status_code, 200, done.content)
        old_key = client.cookies["tao_session"].value
        # 登录前的令牌不能再用，响应里的新令牌可以
        stale = send(client, "delete", "/session", **{"X-CSRF-Token": first["csrf_token"]})
        self.assertEqual(stale.status_code, 403)
        token = done.json()["csrf_token"]
        again = send(client, "post", "/session", body, **{"X-CSRF-Token": token})
        self.assertNotEqual(client.cookies["tao_session"].value, old_key)
        self.assertFalse(Session.objects.filter(session_key=old_key).exists())
        token = again.json()["csrf_token"]
        out = send(client, "delete", "/session", **{"X-CSRF-Token": token})
        self.assertEqual(out.status_code, 200)
        self.assertIsNone(send(client, "get", "/session").json()["user"])
        self.assertFalse(Session.objects.exists())

    def test_epoch_or_disable_ends_the_session_at_once(self):
        for change in ({"session_epoch": 2}, {"is_active": False}):
            UserAccount.objects.update(is_active=True, session_epoch=1)
            client = Client()
            login(client, "linxia")
            self.assertIsNotNone(send(client, "get", "/session").json()["user"])
            UserAccount.objects.update(**change)
            self.assertIsNone(send(client, "get", "/session").json()["user"])
            self.assertEqual(send(client, "get", "/admin/users").status_code, 401)

    def test_password_changed_while_logging_in_leaves_no_valid_session(self):
        def changed_meanwhile(raw, digest):
            UserAccount.objects.update(session_epoch=2)
            return verify_password(raw, digest)

        client = Client()
        with mock.patch.object(service, "verify_password", changed_meanwhile):
            login(client, "linxia")
        self.assertIsNone(send(client, "get", "/session").json()["user"])


class IdentityTests(RealDbTestCase):
    """取数前的身份检查，以及写入前的共享锁。"""

    def setUp(self):
        self.user = make_user("linxia")

    def ctx(self, actor="user", **changes):
        fields = {"user_id": self.user.id, "session_epoch": 1, **changes}
        return AccessContext(actor=actor, process="web", **fields)

    def code(self, ctx):
        with self.assertRaises(Problem) as caught:
            service.check_identity(ctx)
        return caught.exception.code

    def test_user_needs_live_session_and_agent_only_active_account(self):
        service.check_identity(self.ctx())
        UserAccount.objects.update(session_epoch=2)
        self.assertEqual(self.code(self.ctx()), "UNAUTHENTICATED")
        self.assertEqual(self.code(self.ctx(session_epoch=None)), "UNAUTHENTICATED")
        service.check_identity(self.ctx("agent", session_epoch=None))
        UserAccount.objects.update(is_active=False)
        self.assertEqual(self.code(self.ctx(session_epoch=2)), "UNAUTHENTICATED")
        self.assertEqual(self.code(self.ctx("agent")), "ACCOUNT_DISABLED")
        self.assertEqual(self.code(self.ctx("agent", user_id=uuid4())), "ACCOUNT_DISABLED")
        self.assertEqual(self.code(self.ctx(user_id=None)), "UNAUTHENTICATED")

    def test_registered_with_common_access(self):
        from tao.common import access

        self.assertNotIn("identity", access.missing())

    def test_assert_active(self):
        with transaction.atomic():
            self.assertEqual(service.assert_active(self.user.id).id, self.user.id)
        UserAccount.objects.update(is_active=False)
        with self.assertRaises(Problem) as caught, transaction.atomic():
            service.assert_active(self.user.id)
        self.assertEqual(caught.exception.code, "ACCOUNT_DISABLED")
        with self.assertRaises(RuntimeError):
            service.assert_active(self.user.id)

    def test_assert_active_shares_with_others_but_blocks_changes(self):
        with transaction.atomic():
            service.assert_active(self.user.id)

            def other(i):
                with transaction.atomic(), connection.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '200ms'")
                    if i == 0:
                        return service.assert_active(self.user.id).is_active
                    try:
                        with transaction.atomic():
                            UserAccount.objects.filter(id=self.user.id).update(is_active=False)
                    except OperationalError:
                        return "blocked"

            self.assertEqual(in_threads(2, other), [True, "blocked"])
