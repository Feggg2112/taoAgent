"""用户管理、最后一个管理员、交接用的账号函数、首个管理员命令和治理审计列表。"""

import io
import json
import os
import tempfile
import threading
import time
from unittest import mock
from uuid import uuid4

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext

from tao.accounts import transfer, users
from tao.accounts.models import UserAccount
from tao.accounts.service import CurrentUser, assert_active
from tao.audit import service as audit
from tao.audit.models import AuditLog
from tao.boards.models import Board, BoardVersion
from tao.common.db import atomic, execute, rows
from tao.common.errors import Problem
from tao.common.ids import encode_id
from tao.common.passwords import hash_password
from tao.sharing.models import ShareLink
from tao.sources.models import DataSource, StructureRevision
from tests.test_accounts_session import PASSWORD, RealDbTestCase, in_threads, login, send

DIGEST = hash_password(PASSWORD)


def person(login_name: str, role: str = "member", **fields) -> UserAccount:
    """写入一个账号，共用同一个摘要以节省时间。"""
    fields.setdefault("display_name", login_name)
    # 编号按毫秒递增，隔开一点让先后顺序确定
    time.sleep(0.002)
    return UserAccount.objects.create(
        login_name=login_name, password_hash=DIGEST, role=role, **fields
    )


def current(account: UserAccount) -> CurrentUser:
    """该账号此刻的登录身份。"""
    a = UserAccount.objects.get(id=account.id)
    return CurrentUser(a.id, a.login_name, a.display_name, a.role, a.session_epoch)


def source(owner: UserAccount, name: str, *, personal: bool = False) -> DataSource:
    """写入一个来源和它的结构。"""
    made = DataSource.objects.create(
        name=name,
        kind="csv" if personal else "mysql",
        scope="personal" if personal else "platform",
        owner_id=owner.id if personal else None,
        created_id=owner.id,
    )
    StructureRevision.objects.create(
        source_id=made.id, revision_no=1, snapshot={}, fingerprint=str(made.id)
    )
    return made


def shared_board(owner: UserAccount, src: DataSource, title: str, *, share: bool = True) -> Board:
    """写入一个看板，可以带一条链接。"""
    board = Board.objects.create(owner_id=owner.id, source_id=src.id, title=title)
    if share:
        version = BoardVersion.objects.create(
            board_id=board.id,
            version_no=1,
            source_id=src.id,
            structure_id=StructureRevision.objects.get(source_id=src.id).id,
            analysis={}, page={}, interaction={}, content_hash="x",
            created_id=owner.id,
        )  # fmt: skip
        ShareLink.objects.create(
            board_id=board.id,
            version_id=version.id,
            created_id=owner.id,
            secret_hash=os.urandom(32),
            secret_ciphertext=b"c", secret_nonce=b"n", key_version="k1",
            theme_accent="violet", theme_mode="light",
        )  # fmt: skip
    return board


def grant(src: DataSource, user: UserAccount, by: UserAccount) -> None:
    """授权一个来源。"""
    execute(
        "INSERT INTO source_grant (source_id, user_id, granted_by) VALUES (%s, %s, %s)",
        [src.id, user.id, by.id],
    )


def everything_about(owner_id) -> list:
    """停用前后要逐字相同的内容。"""
    return [
        rows("SELECT * FROM board WHERE owner_id = %s ORDER BY id", [owner_id]),
        rows("SELECT * FROM data_source ORDER BY id"),
        rows("SELECT * FROM source_grant ORDER BY id"),
        rows("SELECT * FROM share_link ORDER BY id"),
        rows("SELECT * FROM share_state ORDER BY share_id"),
    ]


class UserListTests(TestCase):
    """列表、搜索、筛选、翻页和数量。"""

    def setUp(self):
        self.admin = person("boss", "admin", display_name="周岩")
        self.lin = person("linxia", display_name="林夏")
        self.zhou = person("zhouning", display_name="周宁", is_active=False)

    def names(self, **query):
        items, cursor = users.list_users(current(self.admin), **query)
        return [x.login_name for x in items], cursor

    def test_order_search_and_status(self):
        self.assertEqual(self.names(), (["zhouning", "linxia", "boss"], None))
        self.assertEqual(self.names(q="周")[0], ["zhouning", "boss"])
        self.assertEqual(self.names(q=" LIN ")[0], ["linxia"])
        self.assertEqual(self.names(q="周", status="active")[0], ["boss"])
        self.assertEqual(self.names(status="disabled")[0], ["zhouning"])
        for literal in ("%", "_", "\\", "'"):
            self.assertEqual(self.names(q=literal)[0], [], literal)

    def test_cursor_walks_every_row_and_is_bound_to_the_query(self):
        first, cursor = self.names(limit=2)
        second, end = self.names(limit=2, cursor=cursor)
        self.assertEqual((first + second, end), (["zhouning", "linxia", "boss"], None))
        for changed in ({"q": "周"}, {"status": "active"}):
            with self.assertRaises(Problem) as caught:
                self.names(cursor=cursor, **changed)
            self.assertEqual(caught.exception.status, 422)

    def test_counts_match_what_the_account_owns(self):
        platform, other = source(self.admin, "销售库"), source(self.admin, "已删除的库")
        own = source(self.lin, "台账", personal=True)
        gone = source(self.lin, "旧台账", personal=True)
        execute(
            "UPDATE data_source SET deleted_at = now() WHERE id IN (%s, %s)", [gone.id, other.id]
        )
        for src in (platform, other):
            grant(src, self.lin, self.admin)
        shared_board(self.lin, platform, "维护中，仍算有效")
        ended = shared_board(self.lin, own, "已归档")
        execute("UPDATE board SET archived_at = now() WHERE id = %s", [ended.id])
        shared_board(self.lin, own, "没有分享", share=False)
        # 没有授权的来源，链接按永久失效处理
        shared_board(self.lin, source(self.admin, "没授权的库"), "无授权")

        with CaptureQueriesContext(connection) as captured:
            items, _ = users.list_users(current(self.admin))
        # 取当前身份一条，列表和全部数量一条
        self.assertEqual(len(captured), 2)
        lin = next(x for x in items if x.id == self.lin.id)
        self.assertEqual(
            (
                lin.boards,
                lin.archived_boards,
                lin.personal_files,
                lin.source_grants,
                lin.active_shares,
            ),
            (4, 1, 1, 1, 1),
        )
        self.assertTrue(lin.handover_available)
        boss = next(x for x in items if x.id == self.admin.id)
        self.assertEqual((boss.boards, boss.personal_files, boss.active_shares), (0, 0, 0))
        self.assertFalse(boss.handover_available)


class UserChangeTests(RealDbTestCase):
    """添加、改角色、停用启用和重置密码，经过接口。"""

    def setUp(self):
        self.admin = person("boss", "admin", display_name="周岩")
        self.lin = person("linxia", display_name="林夏")
        self.client = Client()
        login(self.client, "boss")

    def patch(self, account, client=None, **body):
        path = f"/admin/users/{encode_id('user', account.id)}"
        return send(client or self.client, "patch", path, body)

    def test_members_get_403_and_visitors_401(self):
        member = Client()
        login(member, "linxia")
        path = f"/admin/users/{encode_id('user', self.lin.id)}"
        for method, url, body in (
            ("get", "/admin/users", None),
            ("get", "/admin/audit-logs", None),
            ("post", "/admin/users", {"login_name": "x", "password": "x", "display_name": "x"}),
            ("patch", path, {"role": "admin"}),
        ):
            self.assertEqual(send(member, method, url, body).status_code, 403, url)
            self.assertEqual(send(Client(), method, url, body).status_code, 401, url)
        self.lin.refresh_from_db()
        self.assertEqual(self.lin.role, "member")

    def test_create_then_login(self):
        body = {"login_name": "NewOne", "password": PASSWORD, "display_name": "新人"}
        made = send(self.client, "post", "/admin/users", body)
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(
            {k: made.json()[k] for k in ("login_name", "role", "registered_via", "is_active")},
            {
                "login_name": "newone",
                "role": "member",
                "registered_via": "admin",
                "is_active": True,
            },
        )
        self.assertEqual(login(Client(), "newone").status_code, 200)
        self.assertEqual(send(self.client, "post", "/admin/users", body).status_code, 409)
        entry = AuditLog.objects.get()
        self.assertEqual((entry.action, entry.actor_id), ("account.create", self.admin.id))
        self.assertNotIn(PASSWORD, json.dumps(entry.detail))

    def test_disable_reports_counts_and_touches_nothing_else(self):
        src = source(self.admin, "销售库")
        grant(src, self.lin, self.admin)
        source(self.lin, "台账", personal=True)
        shared_board(self.lin, src, "经营看板")
        victim = Client()
        login(victim, "linxia")
        before = everything_about(self.lin.id)

        done = self.patch(self.lin, is_active=False)
        self.assertEqual(done.status_code, 200, done.content)
        body = done.json()
        self.assertEqual(
            (
                body["is_active"],
                body["board_count"],
                body["file_count"],
                body["active_share_count"],
            ),
            (False, 1, 1, 1),
        )
        self.assertEqual(everything_about(self.lin.id), before)
        self.assertIsNone(send(victim, "get", "/session").json()["user"])
        self.assertEqual(login(Client(), "linxia").json()["code"], "ACCOUNT_DISABLED")

        self.assertEqual(self.patch(self.lin, is_active=False).status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action="account.disable").count(), 1)
        self.assertEqual(self.patch(self.lin, is_active=True).status_code, 200)
        self.assertIsNone(send(victim, "get", "/session").json()["user"])
        self.assertEqual(login(Client(), "linxia", addr="10.0.0.9").status_code, 200)

    def test_reset_password_ends_old_sessions(self):
        victim = Client()
        login(victim, "linxia")
        self.assertEqual(self.patch(self.lin, password="short").status_code, 422)
        self.assertEqual(self.patch(self.lin, password="Lantern77z").status_code, 200)
        self.assertIsNone(send(victim, "get", "/session").json()["user"])
        self.assertEqual(login(Client(), "linxia").status_code, 401)
        self.assertEqual(login(Client(), "linxia", "Lantern77z").status_code, 200)
        self.assertNotIn("Lantern77z", str(list(AuditLog.objects.values())))

    def test_role_change_applies_to_the_next_request(self):
        other = Client()
        login(other, "linxia")
        self.assertEqual(self.patch(self.lin, role="admin").status_code, 200)
        self.assertEqual(send(other, "get", "/admin/users").status_code, 200)
        self.assertEqual(self.patch(self.lin, role="member").status_code, 200)
        self.assertEqual(send(other, "get", "/admin/users").status_code, 403)
        entry = AuditLog.objects.latest("id")
        self.assertEqual((entry.detail["from"], entry.detail["to"]), ("admin", "member"))

    def test_unknown_id_and_empty_change(self):
        for bad in (encode_id("user", uuid4()), "us_bad", encode_id("board", self.lin.id)):
            got = send(self.client, "patch", f"/admin/users/{bad}", {"is_active": False})
            self.assertEqual(got.status_code, 404, bad)
        self.assertEqual(self.patch(self.lin).status_code, 422)

    def test_last_active_admin_stays(self):
        person("sleeping", "admin", is_active=False)
        for change in ({"is_active": False}, {"role": "member"}):
            got = self.patch(self.admin, **change)
            self.assertEqual((got.status_code, got.json()["code"]), (409, "STATE_CONFLICT"))
        # 整次提交一起回退，密码也没有改
        self.assertEqual(
            self.patch(self.admin, is_active=False, password="Lantern77z").status_code, 409
        )
        self.assertEqual(login(Client(), "boss").status_code, 200)
        self.assertFalse(AuditLog.objects.exists())
        person("second", "admin")
        self.assertEqual(self.patch(self.admin, role="member").status_code, 200)

    def test_two_admins_cannot_remove_each_other(self):
        second = person("second", "admin")
        for changes in ({"is_active": False}, {"role": "member"}):
            UserAccount.objects.filter(id__in=[self.admin.id, second.id]).update(
                is_active=True, role="admin"
            )
            pair = [(current(self.admin), second.id), (current(second), self.admin.id)]

            def remove(i, pair=pair, changes=changes):
                try:
                    users.update_user(*pair[i], **changes)
                    return "done"
                except Problem as exc:
                    return exc.code

            results = in_threads(2, remove)
            # 后到的发现自己已不是启用的管理员，或会让平台没有管理员
            self.assertEqual(results.count("done"), 1, results)
            self.assertEqual(UserAccount.objects.filter(role="admin", is_active=True).count(), 1)

    def test_admins_stepping_down_together_leave_one(self):
        admins = [self.admin] + [person(f"admin{i}", "admin") for i in range(3)]
        actors = [current(a) for a in admins]

        def step_down(i):
            try:
                users.update_user(actors[i], actors[i].id, role="member")
                return "done"
            except Problem as exc:
                return exc.code

        self.assertEqual(
            sorted(in_threads(4, step_down)), ["STATE_CONFLICT", "done", "done", "done"]
        )


class TransferTests(RealDbTestCase):
    """交接用的账号函数。"""

    def setUp(self):
        self.admin = person("boss", "admin")
        self.lin = person("linxia")
        self.zhou = person("zhouyan")

    def run_transfer(self, src, dst, actor, *, with_admin=False):
        with atomic():
            locked = transfer.lock_accounts(src.id, dst.id, actor_id=actor.id)
            transfer.stop_source(locked, with_admin=with_admin)

    def refused(self, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            self.run_transfer(*args, **kwargs)
        return caught.exception.code

    def state(self, account):
        a = UserAccount.objects.get(id=account.id)
        return a.role, a.is_active, a.session_epoch

    def test_stops_source_only(self):
        self.run_transfer(self.lin, self.zhou, self.admin)
        self.assertEqual(self.state(self.lin), ("member", False, 2))
        self.assertEqual(self.state(self.zhou), ("member", True, 1))
        # 已停用的账号照样可以交接
        self.run_transfer(self.lin, self.zhou, self.admin)

    def test_refusals_change_nothing(self):
        off = person("offline", is_active=False)
        ghost = UserAccount(id=uuid4())
        self.assertEqual(self.refused(self.lin, self.lin, self.admin), "STATE_CONFLICT")
        self.assertEqual(self.refused(self.lin, off, self.admin), "STATE_CONFLICT")
        self.assertEqual(self.refused(self.lin, ghost, self.admin), "STATE_CONFLICT")
        self.assertEqual(self.refused(ghost, self.lin, self.admin), "NOT_FOUND")
        self.assertEqual(self.refused(self.lin, self.zhou, self.zhou), "FORBIDDEN")
        self.assertEqual(
            self.refused(self.lin, self.zhou, self.admin, with_admin=True), "VALIDATION_FAILED"
        )
        self.assertEqual(self.refused(self.admin, self.zhou, self.admin), "STATE_CONFLICT")
        self.assertEqual(self.state(self.admin), ("admin", True, 1))
        self.assertEqual(self.state(self.lin), ("member", True, 1))

    def test_last_admin_can_leave_by_handing_over_the_role(self):
        self.assertTrue(transfer.leaves_no_admin(self.admin.id, with_admin=False))
        self.assertFalse(transfer.leaves_no_admin(self.admin.id, with_admin=True))
        self.assertFalse(transfer.leaves_no_admin(self.lin.id, with_admin=False))
        self.run_transfer(self.admin, self.zhou, self.admin, with_admin=True)
        self.assertEqual(self.state(self.admin), ("member", False, 2))
        self.assertEqual(self.state(self.zhou), ("admin", True, 1))

    def test_opposite_transfers_do_not_deadlock(self):
        pairs = [(self.lin, self.zhou), (self.zhou, self.lin)]

        def go(i):
            try:
                self.run_transfer(*pairs[i], self.admin)
                return "done"
            except Problem as exc:
                return exc.code

        self.assertEqual(sorted(in_threads(2, go)), ["STATE_CONFLICT", "done"])

    def test_two_admins_transferred_at_once_leave_one(self):
        """两次交接锁的是不同的账号行，只靠行锁会同时停掉最后两个管理员。"""
        second = person("second", "admin")
        jobs = [(self.admin, self.lin, self.admin), (second, self.zhou, second)]

        def go(i):
            try:
                self.run_transfer(*jobs[i])
                return "done"
            except Problem as exc:
                return exc.code

        self.assertEqual(sorted(in_threads(2, go)), ["STATE_CONFLICT", "done"])
        self.assertEqual(UserAccount.objects.filter(role="admin", is_active=True).count(), 1)

    def test_writes_as_the_source_wait_and_are_then_refused(self):
        locked, seen = threading.Event(), []

        def go(i):
            if i == 0:
                with atomic():
                    pair = transfer.lock_accounts(self.lin.id, self.zhou.id, actor_id=self.admin.id)
                    transfer.stop_source(pair, with_admin=False)
                    locked.set()
                    # 等到另一个连接确实卡在这一行上再提交
                    for _ in range(200):
                        waiting = rows(
                            "SELECT count(*) AS n FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
                            " WHERE NOT l.granted AND a.datname = current_database()"
                        )[0]["n"]
                        if waiting:
                            seen.append(waiting)
                            break
                        threading.Event().wait(0.02)
                return "handed"
            locked.wait(10)
            try:
                with atomic():
                    assert_active(self.lin.id)
                return "wrote"
            except Problem as exc:
                return exc.code

        self.assertEqual(in_threads(2, go), ["handed", "ACCOUNT_DISABLED"])
        self.assertTrue(seen)


class CreateAdminTests(RealDbTestCase):
    """部署命令。"""

    def run_command(self, *, name="boss", password=PASSWORD, file=None):
        out = io.StringIO()
        env = {"TAO_ADMIN_PASSWORD_FILE": file} if file else {}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch("sys.stdin", io.StringIO(password + "\n")),
        ):
            call_command("create_admin", login_name=name, display_name="管理员", stdout=out)
        return out.getvalue()

    def test_from_stdin_then_repeat_is_harmless(self):
        text = self.run_command(name="Boss")
        self.assertNotIn(PASSWORD, text)
        self.assertEqual(login(Client(), "boss").json()["user"]["role"], "admin")
        entry = AuditLog.objects.get()
        self.assertEqual((entry.actor_kind, entry.actor_id), ("system", None))
        self.assertIn("没有改动", self.run_command(name="another"))
        self.assertEqual(UserAccount.objects.count(), 1)

    def test_from_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
            f.write("Lantern77z\n")
            f.flush()
            self.run_command(password="ignored", file=f.name)
        self.assertEqual(login(Client(), "boss", "Lantern77z").status_code, 200)

    def test_refuses_weak_missing_and_taken(self):
        person("linxia")
        for kwargs in (
            {"password": "password1"},
            {"password": ""},
            {"file": "/nonexistent/secret"},
            {"name": "1abc"},
            {"name": "linxia"},
        ):
            with self.assertRaises(CommandError, msg=str(kwargs)):
                self.run_command(**kwargs)
        self.assertFalse(UserAccount.objects.filter(role="admin").exists())

    def test_password_is_not_a_command_line_option(self):
        with self.assertRaises((CommandError, TypeError)):
            call_command("create_admin", "--login-name=a", "--display-name=b", "--password=c")


class AuditListTests(TestCase):
    """治理审计列表。"""

    def setUp(self):
        self.admin = person("boss", "admin", display_name="周岩")
        connection._tao_testing = True
        self.addCleanup(delattr, connection, "_tao_testing")
        self.client = Client()
        login(self.client, "boss")

    def get(self, query=""):
        got = send(self.client, "get", f"/admin/audit-logs{query}")
        self.assertEqual(got.status_code, 200, got.content)
        return got.json()

    def test_names_result_reason_and_nothing_else(self):
        src = source(self.admin, "销售库")
        board = shared_board(self.admin, src, "经营看板")
        link = ShareLink.objects.get(board_id=board.id)
        audit.record(
            "share.revoke", target_kind="share", target_id=link.id, actor_id=self.admin.id,
            detail={"name": "旧名称", "link": "https://x/s#secret", "password": "p"},
        )  # fmt: skip
        audit.record(
            "relation.confirm", target_kind="relation", target_id=uuid4(), source_id=src.id,
            actor_id=self.admin.id,
        )  # fmt: skip
        audit.record(
            "account.handover_failed", target_kind="user", target_id=self.admin.id,
            actor_kind="system", detail={"reason": "等待超时"},
        )  # fmt: skip
        audit.record("something.new", target_kind="draft", target_id=uuid4(),
                     detail={"name": "记下的名称"})  # fmt: skip

        new, failed, relation, share = self.get()["items"]
        self.assertEqual(share["target"], {
            "kind": "share", "id": encode_id("share", link.id), "name": "经营看板",
        })  # fmt: skip
        self.assertEqual(share["actor"]["name"], "周岩")
        self.assertEqual((share["action_label"], share["result"]), ("取消分享", "succeeded"))
        self.assertEqual(relation["target"]["name"], "销售库")
        self.assertEqual(
            (failed["action_label"], failed["result"], failed["reason"]),
            ("资产交接", "failed", "等待超时"),
        )
        self.assertEqual(failed["actor"], {"kind": "system", "id": None, "name": None})
        self.assertEqual((new["action_label"], new["target"]["id"]), ("something.new", None))
        self.assertEqual(new["target"]["name"], "记下的名称")
        self.assertNotIn("secret", json.dumps(self.get()))

    def test_pages_newest_first(self):
        for i in range(5):
            audit.record("account.create", target_kind="user", detail={"name": f"n{i}"})
        first = self.get("?limit=3")
        audit.record("account.create", target_kind="user", detail={"name": "later"})
        second = self.get(f"?limit=3&cursor={first['next_cursor']}")
        got = [x["target"]["name"] for x in first["items"] + second["items"]]
        self.assertEqual(got, ["n4", "n3", "n2", "n1", "n0"])
        self.assertIsNone(second["next_cursor"])
        bad = send(self.client, "get", "/admin/audit-logs?cursor=xx")
        self.assertEqual(bad.status_code, 422)

    def test_empty_page(self):
        self.assertEqual(self.get(), {"items": [], "next_cursor": None})
