"""公共底座：编号、游标、加密、幂等、限速和事件登记。"""

from unittest import mock
from uuid import uuid4

from django.db import connection, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from tao.accounts.models import UserAccount
from tao.common import events, idempotency, ratelimit
from tao.common.crypto import seal, unseal
from tao.common.errors import Problem
from tao.common.ids import decode_id, encode_id, new_uuid, try_decode_id
from tao.common.pagination import decode_cursor, encode_cursor
from tao.common.passwords import check_strength, hash_password, verify_password


class IdTests(SimpleTestCase):
    """编号互转与排序。"""

    def test_round_trip_and_order(self):
        ids = [new_uuid() for _ in range(200)]
        self.assertTrue(all(u.version == 7 for u in ids))
        self.assertEqual([decode_id("board", encode_id("board", u)) for u in ids], ids)
        self.assertEqual(len(encode_id("board", ids[0])), 29)

    def test_wrong_prefix_or_garbage_is_not_found(self):
        text = encode_id("board", uuid4())
        self.assertIsNone(try_decode_id("version", text))
        for bad in ("", "bd_", "bd_" + "U" * 26, "bd_" + "Z" * 26):
            with self.assertRaises(Problem) as caught:
                decode_id("board", bad)
            self.assertEqual(caught.exception.code, "NOT_FOUND")


class CryptoTests(SimpleTestCase):
    """密文绑定所属对象，游标绑定条件。"""

    def test_ciphertext_cannot_move_to_another_owner(self):
        box = seal("秘密".encode(), aad=b"a")
        self.assertEqual(
            unseal(box.ciphertext, box.nonce, box.key_version, aad=b"a").decode(), "秘密"
        )
        with self.assertRaises(ValueError):
            unseal(box.ciphertext, box.nonce, box.key_version, aad=b"b")

    def test_cursor_is_bound_to_conditions(self):
        cursor = encode_cursor(["2026-12-01", 7], bind={"user": 1, "q": "甲"})
        self.assertEqual(decode_cursor(cursor, bind={"q": "甲", "user": 1}), ["2026-12-01", 7])
        for bind in ({"user": 2, "q": "甲"}, {"user": 1, "q": "乙"}):
            with self.assertRaises(Problem) as caught:
                decode_cursor(cursor, bind=bind)
            self.assertEqual(caught.exception.status, 422)

    def test_password_rules(self):
        digest = hash_password("Tao2026ok")
        self.assertTrue(verify_password("Tao2026ok", digest))
        self.assertFalse(verify_password("tao2026ok", digest))
        for raw, both in (
            ("a1b2c3", True),
            ("password1", True),
            ("onlyletters", True),
            ("aaaaaaaa", False),
        ):
            with self.assertRaises(Problem):
                check_strength(raw, field="password", need_letter_and_digit=both)
        check_strength("只有中文密码可以吗", field="password", need_letter_and_digit=False)


class IdempotencyTests(TestCase):
    """同一个键只处理一次。"""

    def setUp(self):
        self.user = UserAccount.objects.create(
            login_name="linxia", display_name="林夏", password_hash="x"
        )

    def test_first_replay_and_mismatch(self):
        with transaction.atomic():
            self.assertIsNone(
                idempotency.claim(self.user.id, "save_version", "k", {"a": 1, "b": 2})
            )
            idempotency.complete(self.user.id, "save_version", "k", {"version_id": "vr_1"})
        with transaction.atomic():
            again = idempotency.claim(self.user.id, "save_version", "k", {"b": 2, "a": 1})
            self.assertEqual((again.status_code, again.response), (201, {"version_id": "vr_1"}))
            with self.assertRaises(Problem) as caught:
                idempotency.claim(self.user.id, "save_version", "k", {"a": 2})
        self.assertEqual(caught.exception.code, "IDEMPOTENCY_MISMATCH")


class RateLimitTests(TransactionTestCase):
    """计数单独提交，时段过后重新开始。"""

    def test_counts_and_window(self):
        self.assertEqual([ratelimit.hit("login", "a|1", 900).hits for _ in range(3)], [1, 2, 3])
        self.assertEqual(ratelimit.hit("login", "a|2", 900).hits, 1)
        with connection.cursor() as cur:
            cur.execute("UPDATE rate_counter SET window_started_at = now() - interval '16 minutes'")
        self.assertEqual(ratelimit.hit("login", "a|1", 900).hits, 1)
        ratelimit.clear("login", "a|1")
        self.assertEqual(ratelimit.hit("login", "a|1", 900).hits, 1)

    def test_refuses_to_run_inside_business_transaction(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            ratelimit.hit("login", "a|1", 900)


class EventTests(TestCase):
    """事件在同一个事务里执行，处理失败时整体回滚。"""

    def test_handler_failure_rolls_back(self):
        def boom(event):
            raise RuntimeError("处理失败")

        with mock.patch.dict(events._handlers[events.SourceAccessRevoked], {"sharing": boom}):
            with self.assertRaises(RuntimeError), transaction.atomic():
                UserAccount.objects.create(
                    login_name="temp01", display_name="临时", password_hash="x"
                )
                events.emit(events.SourceAccessRevoked(uuid4(), (uuid4(),)))
        self.assertFalse(UserAccount.objects.filter(login_name="temp01").exists())

    def test_unknown_module_is_rejected(self):
        with self.assertRaises(RuntimeError):
            events.register(events.BoardArchived, "catalog", lambda e: None)
