from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "local-engine"))

from database import crypto, db, policy_coverages, repo
from mobile_account_test_helpers import TestClient
from mobile_account_test_helpers import create_app
from lan_sync.bridge import ProductionBridge
from lan_sync.store import ConflictKind, SyncStore, ValidationError


class ProductionBridgeIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "synthetic-production.sqlite3"
        self.old_env = {key: os.environ.get(key) for key in ("CUSTOMER_DB_PATH", "CUSTOMER_DB_KEY_B64")}
        os.environ["CUSTOMER_DB_PATH"] = str(self.db_path)
        os.environ["CUSTOMER_DB_KEY_B64"] = base64.b64encode(b"b" * 32).decode("ascii")
        crypto.reset_cache()
        conn = db.connect(self.db_path)
        db.init_schema(conn)
        self.customer = repo.create_customer(conn, {
            "name": "합성 고객", "phone": "010-0000-0000", "birth_date": "1990-01-02",
            "address": "합성 주소", "memo": "기준 메모", "occupation": "테스터",
        })
        self.policy = repo.create_policy(conn, self.customer["id"], {
            "insurer": "합성보험", "product_name": "합성 상품", "premium": 12345,
            "policy_number": "SYNTHETIC-ONLY", "insured_period": "100세만기",
        })
        self.consultation = repo.create_consultation(conn, self.customer["id"], {
            "consulted_at": "2026-10-21T00:00:00+00:00", "title": "합성 보장분석",
            "channel": "테스트", "content": "합성 상담 내용",
            "coverage_json": json.dumps([{"name": "합성 담보", "current": 1000}], ensure_ascii=False),
        })
        policy_coverages.create_policy_coverage(conn, self.customer["id"], {
            "policy_id": self.policy["id"], "standard_name": "합성 담보",
            "rider_name": "합성 특약", "amount": 1000,
        })
        conn.close()

        self.store = SyncStore(self.db_path)
        self.store.initialize()
        self.bridge = ProductionBridge(self.store)
        self.bridge.initialize()
        self.bridge.refresh()
        code = self.store.create_pairing_code("synthetic-pc", 60)
        paired = self.store.pair_device(code.code, "synthetic-android", "192.0.2.20")
        self.token = paired.token
        self.auth = self.store.authenticate(paired.token)
        from mobile_account_test_helpers import verifier
        self.store.bind_account(self.auth, verifier().identity)

    def tearDown(self):
        self.store.close()
        crypto.reset_cache()
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def push(self, operation):
        return self.store.push(
            self.auth,
            [operation],
            apply_callback=self.bridge.apply_operation,
            refresh_callback=self.bridge.refresh,
        )[0]

    def customer_snapshot(self):
        return self.store.get_entity("customer", self.customer["id"])

    def test_live_resident_number_requires_registered_signer_and_single_customer_challenge(self):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        signer = ec.generate_private_key(ec.SECP256R1())
        public = signer.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        key = base64.b64encode(public).decode()
        cid = self.customer["id"]
        headers = {"Authorization": "Bearer " + self.token}
        with TestClient(create_app(self.db_path), base_url="https://testserver") as client:
            def post(action, **body):
                return client.post("/v1/profile-read/" + action, headers=headers, json={"key": key, **body})
            self.assertEqual(post("challenge", customer_id=cid).status_code, 428)
            pc_code = self.store.create_pairing_code("synthetic-pc").code
            self.assertEqual(post("enroll", code=pc_code).status_code, 200)
            self.assertEqual(post("enroll", code=pc_code).status_code, 403)
            def proof():
                result = post("challenge", customer_id=cid)
                self.assertEqual(result.status_code, 200)
                challenge = base64.b64decode(result.json()["challenge"])
                return base64.b64encode(signer.sign(challenge, ec.ECDSA(hashes.SHA256()))).decode()
            self.assertEqual(post("reveal", customer_id="other-customer", signature=proof()).status_code, 403)
            signature = proof()
            empty = post("reveal", customer_id=cid, signature=signature)
            self.assertEqual(empty.json(), {"rrn": None})
            self.assertEqual(post("reveal", customer_id=cid, signature=signature).status_code, 403)
            # Generated fixture; never write a real identifier into a test or its output.
            synthetic = "900102" + "1" + "0" * 6
            repo.update_customer(self.store.conn, cid, {"rrn": synthetic})
            found = post("reveal", customer_id=cid, signature=proof())
            self.assertEqual(found.status_code, 200)
            self.assertEqual(found.json()["rrn"].replace("-", ""), synthetic)
            self.assertEqual(found.headers["cache-control"], "no-store")
            sync = client.post("/v1/sync", headers=headers, json={"cursor": 0})
            self.assertNotIn(synthetic, sync.text.replace("-", ""))
            self.assertNotIn("rrn", self.customer_snapshot())
            signature = proof()
            self.store.revoke_device(self.auth.device_id)
            self.assertEqual(post("reveal", customer_id=cid, signature=signature).status_code, 401)

    def test_pc_schema_supplies_customer_policy_consultation_coverages_and_analysis(self):
        pulled = self.store.pull(self.auth, 0, 100)
        kinds = {item["entity_type"] for item in pulled.items}
        self.assertTrue({"customer", "policy", "consultation", "policy_coverage", "coverage_analysis"} <= kinds)
        customer = self.customer_snapshot()
        self.assertEqual("합성 고객", customer["name"])
        self.assertNotIn("rrn", customer)
        analysis = next(item for item in pulled.items if item["entity_type"] == "coverage_analysis")
        self.assertEqual([{"name": "합성 담보", "current": 1000}], analysis["payload"]["summary"])

    def test_offline_customer_patch_persists_to_encrypted_canonical_db_without_losing_fields(self):
        base = self.customer_snapshot()
        result = self.push({
            "operation_id": "mobile-customer-1", "entity_type": "customer",
            "entity_id": self.customer["id"], "base": base,
            "patch": {"phone": "010-9999-9999", "memo": "모바일 메모"}, "deleted": False,
        })
        self.assertEqual("applied", result.status)
        conn = db.connect(self.db_path)
        stored = repo.get_customer(conn, self.customer["id"])
        raw = conn.execute("SELECT phone,memo FROM customers WHERE id=?", (self.customer["id"],)).fetchone()
        conn.close()
        self.assertEqual("010-9999-9999", stored["phone"])
        self.assertEqual("모바일 메모", stored["memo"])
        self.assertEqual("합성 고객", stored["name"])
        self.assertEqual("1990-01-02", stored["birth_date"])
        self.assertTrue(raw["phone"].startswith("enc:v1:"))
        self.assertTrue(raw["memo"].startswith("enc:v1:"))

    def test_mobile_consultation_is_idempotent_and_keeps_reference_integrity(self):
        operation = {
            "operation_id": "mobile-consultation-1", "entity_type": "consultation",
            "entity_id": "mobile-consultation-id", "base": {},
            "patch": {"customer_id": self.customer["id"], "consulted_at": "2026-10-21T01:00:00Z",
                      "title": "오프라인 상담", "channel": "방문", "content": "합성 신규 상담",
                      "follow_up_at": None, "follow_up_done_at": None},
            "deleted": False,
        }
        first = self.push(operation)
        replay = self.push(operation)
        self.assertEqual(first, replay)
        conn = db.connect(self.db_path)
        rows = conn.execute("SELECT COUNT(*) FROM consultations WHERE id='mobile-consultation-id'").fetchone()[0]
        saved = repo.get_consultation(conn, "mobile-consultation-id")
        conn.close()
        self.assertEqual(1, rows)
        self.assertEqual(self.customer["id"], saved["customer_id"])
        self.assertEqual("합성 신규 상담", saved["content"])

    def test_pc_and_mobile_non_overlapping_changes_merge_but_same_field_conflicts(self):
        base = self.customer_snapshot()
        conn = db.connect(self.db_path)
        repo.update_customer(conn, self.customer["id"], {"address": "PC 변경 주소"})
        conn.close()
        self.bridge.refresh()
        merged = self.push({
            "operation_id": "merge-1", "entity_type": "customer", "entity_id": self.customer["id"],
            "base": base, "patch": {"memo": "모바일 변경"}, "deleted": False,
        })
        self.assertEqual("applied", merged.status)
        conn = db.connect(self.db_path)
        after = repo.get_customer(conn, self.customer["id"])
        repo.update_customer(conn, self.customer["id"], {"phone": "010-1111-1111"})
        conn.close()
        self.assertEqual("PC 변경 주소", after["address"])
        self.assertEqual("모바일 변경", after["memo"])
        same_base = self.customer_snapshot()
        self.bridge.refresh()
        conflict = self.push({
            "operation_id": "conflict-1", "entity_type": "customer", "entity_id": self.customer["id"],
            "base": same_base, "patch": {"phone": "010-2222-2222"}, "deleted": False,
        })
        self.assertEqual("conflict", conflict.status)
        item = self.store.list_conflicts(self.auth)[0]
        self.assertEqual(ConflictKind.FIELD.value, item["kind"])
        self.assertEqual("010-1111-1111", item["remote"]["phone"])
        self.assertEqual("010-2222-2222", item["local"]["phone"])

    def test_pc_delete_becomes_tombstone_and_old_mobile_update_is_preserved_as_conflict(self):
        base = self.customer_snapshot()
        conn = db.connect(self.db_path)
        self.assertTrue(repo.delete_customer(conn, self.customer["id"]))
        conn.close()
        self.bridge.refresh()
        tombstones = [item for item in self.store.pull(self.auth, 0, 200).items
                      if item["entity_type"] == "customer" and item["entity_id"] == self.customer["id"] and item["deleted"]]
        self.assertEqual(1, len(tombstones))
        result = self.push({
            "operation_id": "delete-conflict-1", "entity_type": "customer", "entity_id": self.customer["id"],
            "base": base, "patch": {"memo": "오프라인 수정 보존"}, "deleted": False,
        })
        self.assertEqual("conflict", result.status)
        conflict = self.store.list_conflicts(self.auth)[0]
        self.assertEqual(ConflictKind.DELETE_MODIFY.value, conflict["kind"])
        self.assertEqual("오프라인 수정 보존", conflict["local"]["memo"])
        self.assertTrue(conflict["remote_deleted"])

    def test_missing_canonical_customer_is_a_delete_conflict_and_pc_choice_is_idempotent(self):
        missing_id = "customer-only-on-mobile"
        base = {"phone": "010-0000-0000", "address": "합성 기준 주소", "memo": "기준"}
        operation = {
            "operation_id": "orphan-mobile-edit",
            "entity_type": "customer",
            "entity_id": missing_id,
            "base": base,
            "patch": {**base, "memo": "합성 모바일 -폰수정"},
            "deleted": False,
        }

        result = self.push(operation)
        self.assertEqual("conflict", result.status)
        conflict = self.store.list_conflicts(self.auth)[0]
        self.assertEqual(ConflictKind.DELETE_MODIFY.value, conflict["kind"])
        self.assertTrue(conflict["remote_deleted"])

        with self.assertRaisesRegex(ValidationError, "customer no longer exists in canonical database"):
            self.store.resolve_conflict(
                self.auth,
                conflict["id"],
                operation["patch"],
                deleted=False,
                apply_callback=self.bridge.apply_operation,
                refresh_callback=self.bridge.refresh,
            )
        self.assertEqual(1, len(self.store.list_conflicts(self.auth)))

        first = self.store.resolve_conflict(
            self.auth,
            conflict["id"],
            {},
            deleted=True,
            apply_callback=self.bridge.apply_operation,
            refresh_callback=self.bridge.refresh,
        )
        replay = self.store.resolve_conflict(
            self.auth,
            conflict["id"],
            {},
            deleted=True,
            apply_callback=self.bridge.apply_operation,
            refresh_callback=self.bridge.refresh,
        )
        self.assertEqual("resolved", first["status"])
        self.assertEqual(first["payload"], replay["payload"])
        self.assertTrue(replay["deleted"])

    def test_failure_after_canonical_write_rolls_back_both_canonical_and_sync_state_then_restart_retries(self):
        base = self.customer_snapshot()
        operation = {
            "operation_id": "fault-1", "entity_type": "customer", "entity_id": self.customer["id"],
            "base": base, "patch": {"phone": "010-7777-7777"}, "deleted": False,
        }
        self.bridge.fault_hook = lambda stage: (_ for _ in ()).throw(RuntimeError("injected")) if stage == "after_canonical_write" else None
        with self.assertRaisesRegex(RuntimeError, "injected"):
            self.push(operation)
        conn = db.connect(self.db_path)
        self.assertEqual("010-0000-0000", repo.get_customer(conn, self.customer["id"])["phone"])
        conn.close()
        self.assertEqual(base["phone"], self.customer_snapshot()["phone"])
        self.assertEqual(0, self.store.operation_count())

        self.store.close()
        self.store = SyncStore(self.db_path)
        self.store.initialize()
        self.bridge = ProductionBridge(self.store)
        self.bridge.initialize()
        self.bridge.refresh()
        self.bridge.fault_hook = None
        result = self.push(operation)
        self.assertEqual("applied", result.status)
        conn = db.connect(self.db_path)
        self.assertEqual("010-7777-7777", repo.get_customer(conn, self.customer["id"])["phone"])
        conn.close()

    def test_address_a_to_b_keeps_device_conflict_and_relations_then_resolves_exact_mobile_value(self):
        base = self.customer_snapshot()
        conn = db.connect(self.db_path)
        repo.update_customer(conn, self.customer["id"], {"memo": "충돌-PC-b"})
        relation_before = {
            "policies": conn.execute("SELECT COUNT(*) FROM policies WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "consultations": conn.execute("SELECT COUNT(*) FROM consultations WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "coverages": conn.execute("SELECT COUNT(*) FROM policy_coverages WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
        }
        conn.close()
        self.bridge.refresh()
        result = self.push({
            "operation_id": "address-a-mobile-conflict",
            "entity_type": "customer",
            "entity_id": self.customer["id"],
            "base": base,
            "patch": {"memo": "충골-모바일-b"},
            "deleted": False,
        })
        self.assertEqual("conflict", result.status)
        conflict_id = result.conflict_id
        old_device_id = self.auth.device_id

        self.store.close()
        app = create_app(self.db_path)
        self.store = app.state.sync_store
        headers = {"Authorization": f"Bearer {self.token}"}
        with TestClient(app, base_url="https://address-b") as client:
            continuity = client.post("/v1/continuity", headers=headers, json={})
            self.assertEqual(200, continuity.status_code)
            self.assertEqual(old_device_id, continuity.json()["device_id"])
            self.assertIn(conflict_id, continuity.json()["unresolved_conflict_ids"])

            resolved = client.post(
                f"/v1/conflicts/{conflict_id}/resolve",
                headers=headers,
                json={"resolution": {"memo": "충골-모바일-b"}, "deleted": False},
            )
            self.assertEqual(200, resolved.status_code)
            self.assertEqual("충골-모바일-b", resolved.json()["payload"]["memo"])
            refreshed = client.post("/v1/sync", headers=headers, json={"cursor": 0, "operations": []})
            self.assertEqual(200, refreshed.status_code)
            self.assertEqual([], refreshed.json()["conflicts"])

        conn = db.connect(self.db_path)
        canonical = repo.get_customer(conn, self.customer["id"])
        entity_payload = json.loads(conn.execute(
            "SELECT payload FROM sync_entities WHERE entity_type='customer' AND entity_id=?",
            (self.customer["id"],),
        ).fetchone()[0])
        unresolved = conn.execute("SELECT COUNT(*) FROM sync_conflicts WHERE resolved_at IS NULL").fetchone()[0]
        relation_after = {
            "policies": conn.execute("SELECT COUNT(*) FROM policies WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "consultations": conn.execute("SELECT COUNT(*) FROM consultations WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "coverages": conn.execute("SELECT COUNT(*) FROM policy_coverages WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
        }
        conn.close()
        self.assertEqual("충골-모바일-b", canonical["memo"])
        self.assertEqual("충골-모바일-b", entity_payload["memo"])
        self.assertEqual(0, unresolved)
        self.assertEqual(relation_before, relation_after)

        self.store.close()
        restarted = create_app(self.db_path)
        self.store = restarted.state.sync_store
        with TestClient(restarted, base_url="https://address-b-after-restart") as client:
            continuity = client.post("/v1/continuity", headers=headers, json={})
            self.assertEqual(200, continuity.status_code)
            self.assertEqual(old_device_id, continuity.json()["device_id"])
            pulled = client.post("/v1/sync", headers=headers, json={"cursor": 0, "operations": []})
            current = next(
                item["payload"] for item in pulled.json()["changes"]
                if item["entity_type"] == "customer" and item["entity_id"] == self.customer["id"]
            )
            follow_up = client.post("/v1/sync", headers=headers, json={
                "cursor": pulled.json()["next_cursor"],
                "operations": [{
                    "operation_id": "after-address-restart-follow-up",
                    "entity_type": "customer",
                    "entity_id": self.customer["id"],
                    "base": current,
                    "patch": {"address": "재시작 후 합성 주소"},
                    "deleted": False,
                }],
            })
            self.assertEqual(200, follow_up.status_code)
            self.assertEqual("applied", follow_up.json()["results"][0]["status"])

        conn = db.connect(self.db_path)
        after_restart = repo.get_customer(conn, self.customer["id"])
        entity_after_restart = json.loads(conn.execute(
            "SELECT payload FROM sync_entities WHERE entity_type='customer' AND entity_id=?",
            (self.customer["id"],),
        ).fetchone()[0])
        relation_after_restart = {
            "policies": conn.execute("SELECT COUNT(*) FROM policies WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "consultations": conn.execute("SELECT COUNT(*) FROM consultations WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
            "coverages": conn.execute("SELECT COUNT(*) FROM policy_coverages WHERE customer_id=?", (self.customer["id"],)).fetchone()[0],
        }
        conn.close()
        self.assertEqual("충골-모바일-b", after_restart["memo"])
        self.assertEqual("재시작 후 합성 주소", after_restart["address"])
        self.assertEqual("재시작 후 합성 주소", entity_after_restart["address"])
        self.assertEqual(relation_before, relation_after_restart)

    def test_https_protocol_simulates_pc_to_android_offline_outbox_to_pc_and_readback(self):
        self.store.close()
        app = create_app(self.db_path)
        self.store = app.state.sync_store
        code = self.store.create_pairing_code("synthetic-pc", 60)
        with TestClient(app, base_url="https://synthetic-pc") as client:
            paired = client.post("/v1/pair", json={"code": code.code, "device_name": "synthetic-android"})
            self.assertEqual(200, paired.status_code)
            headers = {"Authorization": f"Bearer {paired.json()['token']}"}
            initial = client.post("/v1/sync", headers=headers, json={"cursor": 0, "operations": []})
            self.assertEqual(200, initial.status_code)
            customer_change = next(
                item for item in initial.json()["changes"]
                if item["entity_type"] == "customer" and item["entity_id"] == self.customer["id"]
            )
            offline_operation = {
                "operation_id": "android-outbox-roundtrip", "entity_type": "customer",
                "entity_id": self.customer["id"], "base": customer_change["payload"],
                "patch": {"address": "오프라인 합성 주소"}, "deleted": False,
            }
            reconnected = client.post(
                "/v1/sync", headers=headers,
                json={"cursor": initial.json()["next_cursor"], "operations": [offline_operation]},
            )
            self.assertEqual(200, reconnected.status_code)
            self.assertEqual("applied", reconnected.json()["results"][0]["status"])
            readback = client.post("/v1/sync", headers=headers, json={"cursor": 0, "operations": []})
            same = next(
                item for item in readback.json()["changes"]
                if item["entity_type"] == "customer" and item["entity_id"] == self.customer["id"]
                and item["payload"].get("address") == "오프라인 합성 주소"
            )
            self.assertEqual("오프라인 합성 주소", same["payload"]["address"])
        conn = db.connect(self.db_path)
        self.assertEqual("오프라인 합성 주소", repo.get_customer(conn, self.customer["id"])["address"])
        conn.close()


if __name__ == "__main__":
    unittest.main()
