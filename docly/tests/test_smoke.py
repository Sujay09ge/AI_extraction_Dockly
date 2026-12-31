"""Fast API smoke tests. Run with: python -m unittest discover -s tests -v"""
from __future__ import annotations

import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

_TEST_HOME = tempfile.TemporaryDirectory(prefix="docly-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TEST_HOME.name, 'test.db').as_posix()}"
os.environ["JWT_SECRET"] = "test-only-secret-key-long-enough-for-hmac-256"

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

main.UPLOAD_DIR = Path(_TEST_HOME.name, "uploads")
main.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def fake_ollama(_setting, _prompt, _images):
    return {
        "document_type": "Invoice",
        "fields": {"Invoice number": "INV-TEST-100", "Supplier": "Example Supplies", "Total amount": "₹2,500.00"},
        "tables": [{
            "name": "Line items", "columns": ["Description", "Quantity", "Amount"],
            "rows": [{"Description": "Widget", "Quantity": "2", "Amount": "₹2,500.00"}],
        }],
        "confidence": 0.96,
        "notes": [],
    }


class DoclySmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(main.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        _TEST_HOME.cleanup()

    def create_user(self, suffix: str):
        email = f"test-{suffix}@example.com"
        sent_codes = []
        with patch.object(main, "send_otp_email", side_effect=lambda recipient, code: sent_codes.append((recipient, code))):
            requested = self.client.post("/api/auth/otp/request", json={"email": email})
            self.assertEqual(requested.status_code, 200, requested.text)
            self.assertNotIn("code", requested.json())
            verified = self.client.post("/api/auth/otp/verify", json={"email": email, "code": sent_codes[-1][1]})
        self.assertEqual(verified.status_code, 200, verified.text)
        return {"Authorization": f"Bearer {verified.json()['token']}"}

    def test_email_otp_login_accepts_different_recipient_domains_and_creates_account(self):
        email = "new.person@outlook.com"
        sent_codes = []
        with patch.object(main, "send_otp_email", side_effect=lambda recipient, code: sent_codes.append((recipient, code))):
            requested = self.client.post("/api/auth/otp/request", json={"email": email})
            self.assertEqual(requested.status_code, 200, requested.text)
            self.assertEqual(sent_codes[0][0], email)
            self.assertNotIn(sent_codes[0][1], requested.text)
            verified = self.client.post("/api/auth/otp/verify", json={"email": email, "code": sent_codes[0][1]})
        self.assertEqual(verified.status_code, 200, verified.text)
        self.assertEqual(verified.json()["user"]["email"], email)
        self.assertTrue(verified.json()["is_new_user"])
        self.assertIn("token", verified.json())
        reused = self.client.post("/api/auth/otp/verify", json={"email": email, "code": sent_codes[0][1]})
        self.assertEqual(reused.status_code, 400)

    def test_email_otp_wrong_code_does_not_authenticate(self):
        email = "wrong-code@proton.me"
        with patch.object(main, "send_otp_email"):
            requested = self.client.post("/api/auth/otp/request", json={"email": email})
        self.assertEqual(requested.status_code, 200, requested.text)
        wrong = self.client.post("/api/auth/otp/verify", json={"email": email, "code": "123456"})
        self.assertEqual(wrong.status_code, 400)
        self.assertNotIn("token", wrong.json())

    def test_admin_users_page_requires_configured_admin_and_lists_last_sign_in(self):
        admin_email = "test-docly-owner@example.com"
        main.ADMIN_EMAILS.add(admin_email)
        admin_headers = self.create_user("docly-owner")
        me = self.client.get("/api/me", headers=admin_headers)
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.json()["is_admin"])

        users = self.client.get("/api/admin/users", headers=admin_headers)
        self.assertEqual(users.status_code, 200, users.text)
        matching = [item for item in users.json()["users"] if item["email"] == admin_email]
        self.assertEqual(len(matching), 1)
        self.assertIsNotNone(matching[0]["created_at"])
        self.assertIsNotNone(matching[0]["last_login_at"])

        regular_headers = self.create_user("regular-member")
        forbidden = self.client.get("/api/admin/users", headers=regular_headers)
        self.assertEqual(forbidden.status_code, 403)

    def test_password_routes_are_disabled_to_prevent_otp_bypass(self):
        register = self.client.post("/api/auth/register", json={"anything": "ignored"})
        login = self.client.post("/api/auth/login", json={"anything": "ignored"})
        self.assertEqual(register.status_code, 410)
        self.assertEqual(login.status_code, 410)

    def test_legacy_password_session_token_is_rejected(self):
        headers = self.create_user("legacy-token")
        user_id = self.client.get("/api/me", headers=headers).json()["id"]
        legacy = main.jwt.encode({"sub": user_id, "exp": main.utcnow() + main.timedelta(hours=1)}, main.JWT_SECRET, algorithm=main.JWT_ALGORITHM)
        response = self.client.get("/api/me", headers={"Authorization": f"Bearer {legacy}"})
        self.assertEqual(response.status_code, 401)

    def test_otp_expiry_and_resend_cooldown_are_enforced(self):
        email = "otp-rules@icloud.com"
        sent_codes = []
        with patch.object(main, "send_otp_email", side_effect=lambda recipient, code: sent_codes.append(code)):
            requested = self.client.post("/api/auth/otp/request", json={"email": email})
            self.assertEqual(requested.status_code, 200, requested.text)
            resend_too_soon = self.client.post("/api/auth/otp/request", json={"email": email})
            self.assertEqual(resend_too_soon.status_code, 429)
        with main.SessionLocal() as db:
            otp = db.scalar(main.select(main.EmailOTP).where(main.EmailOTP.email == email))
            otp.expires_at = main.datetime.now(main.timezone.utc).replace(tzinfo=None) - main.timedelta(seconds=1)
            db.commit()
        expired = self.client.post("/api/auth/otp/verify", json={"email": email, "code": sent_codes[0]})
        self.assertEqual(expired.status_code, 400)
        self.assertIn("expired", expired.json()["detail"].lower())

    def test_upload_extract_review_and_export(self):
        headers = self.create_user("pipeline")
        mailbox = self.client.post("/api/mailboxes", headers=headers, json={
            "name": "Invoices", "description": "Supplier invoice capture",
            "fields": ["Invoice number", "Supplier", "Total amount"],
            "instructions": "Return printed values only", "engine_mode": "auto",
        })
        self.assertEqual(mailbox.status_code, 201, mailbox.text)
        with patch.object(main, "call_ollama", side_effect=fake_ollama):
            uploaded = self.client.post("/api/documents/upload", headers=headers,
                data={"mailbox_id": mailbox.json()["id"]},
                files={"files": ("invoice.txt", b"Invoice INV-TEST-100\nTotal 2500", "text/plain")})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        document = uploaded.json()[0]
        self.assertEqual(document["status"], "Processed")
        self.assertEqual(document["extracted"]["fields"]["Invoice number"], "INV-TEST-100")
        self.assertEqual(document["extracted"]["tables"][0]["rows"][0]["Quantity"], "2")

        changed = document["extracted"]
        changed["fields"]["Supplier"] = "Verified Supplier Ltd"
        saved = self.client.patch(f"/api/documents/{document['id']}", headers=headers,
            json={"extracted": changed, "status": "Processed"})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["extracted"]["fields"]["Supplier"], "Verified Supplier Ltd")

        for export_format in ("csv", "json", "xlsx"):
            response = self.client.get(f"/api/export?format={export_format}", headers=headers)
            self.assertEqual(response.status_code, 200, response.text[:200])

    def test_rich_field_schema_and_single_document_output_formats(self):
        headers = self.create_user("schema-editor")
        mailbox_response = self.client.post("/api/mailboxes", headers=headers, json={
            "name": "Supplier invoices",
            "fields": [
                {"name": "invoice_number", "description": "The unique invoice ID", "type": "text"},
                {"name": "invoice_date", "description": "Date issued", "type": "date"},
                {"name": "total_amount", "description": "Final amount including tax", "type": "number"},
            ],
            "instructions": "Capture all printed totals.",
            "engine_mode": "text",
        })
        self.assertEqual(mailbox_response.status_code, 201, mailbox_response.text)
        mailbox = mailbox_response.json()
        self.assertEqual(mailbox["fields"], ["invoice_number", "invoice_date", "total_amount"])
        self.assertEqual(mailbox["field_definitions"][0]["description"], "The unique invoice ID")

        changed = self.client.patch(f"/api/mailboxes/{mailbox['id']}", headers=headers, json={
            "name": "Supplier invoices",
            "fields": [
                {"name": "invoice_number", "description": "Invoice code", "type": "text"},
                {"name": "supplier_gstin", "description": "15 character GSTIN", "type": "text"},
            ],
            "engine_mode": "text",
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["fields"], ["invoice_number", "supplier_gstin"])

        with patch.object(main, "call_ollama", side_effect=fake_ollama):
            upload = self.client.post("/api/documents/upload", headers=headers,
                data={"mailbox_id": mailbox["id"]},
                files={"files": ("schema-invoice.txt", b"Invoice INV-1", "text/plain")})
        self.assertEqual(upload.status_code, 201, upload.text)
        document = upload.json()[0]
        self.assertIn("supplier_gstin", document["extracted"]["fields"])
        self.assertIn("invoice_number", {item["name"] for item in document["field_definitions"]})

        object_response = self.client.get(f"/api/documents/{document['id']}/export?format=json&view=object", headers=headers)
        self.assertEqual(object_response.status_code, 200)
        self.assertEqual(object_response.json()["document_type"], "Invoice")
        self.assertIn("invoice_number", object_response.json())
        list_response = self.client.get(f"/api/documents/{document['id']}/export?format=json&view=list", headers=headers)
        self.assertEqual(list_response.status_code, 200)
        self.assertTrue(any(item["field"] == "invoice_number" for item in list_response.json()))
        for export_format in ("csv", "xlsx"):
            response = self.client.get(f"/api/documents/{document['id']}/export?format={export_format}", headers=headers)
            self.assertEqual(response.status_code, 200, response.text[:200])

    def test_new_accounts_get_cpu_friendly_ollama_default(self):
        headers = self.create_user("cpu-model")
        setting = self.client.get("/api/settings/ai", headers=headers)
        self.assertEqual(setting.status_code, 200)
        self.assertEqual(setting.json()["model"], "qwen2.5:1.5b")
        mailboxes = self.client.get("/api/mailboxes", headers=headers)
        self.assertEqual(mailboxes.status_code, 200)
        self.assertGreaterEqual(len(mailboxes.json()[0]["field_definitions"]), 30)
        self.assertIn("supplier_gstin", mailboxes.json()[0]["fields"])

    def test_existing_large_ollama_model_is_migrated_to_small_default(self):
        headers = self.create_user("model-migration")
        user_response = self.client.get("/api/me", headers=headers)
        user_id = user_response.json()["id"]
        with main.SessionLocal() as db:
            setting = db.query(main.AISetting).filter_by(user_id=user_id).one()
            setting.model = "qwen3:8b"
            db.commit()
        refreshed = self.client.get("/api/settings/ai", headers=headers)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(refreshed.json()["model"], "qwen2.5:1.5b")

    def test_ollama_request_uses_cpu_friendly_extraction_options(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"message": {"content": json.dumps({
            "document_type": "Invoice", "fields": {"Invoice number": "INV-1"},
            "tables": [], "confidence": 0.9, "notes": [],
        })}}
        setting = main.AISetting(model="qwen2.5:1.5b", base_url="http://ollama:11434")
        with patch.object(main.httpx, "post", return_value=response) as post:
            result = main.call_ollama(setting, "Extract invoice fields", [])
        self.assertEqual(result["fields"]["Invoice number"], "INV-1")
        request = post.call_args.kwargs["json"]
        self.assertNotIn("think", request)
        self.assertEqual(request["options"]["num_ctx"], 4096)
        self.assertEqual(request["options"]["num_predict"], 512)
        self.assertEqual(request["options"]["repeat_penalty"], 1.12)
        self.assertEqual(request["options"]["repeat_last_n"], 96)
        self.assertEqual(request["format"], "json")
        self.assertEqual(request["keep_alive"], "5m")
        self.assertEqual(post.call_args.kwargs["timeout"].read, 30)


    def test_heuristic_fallback_extracts_invoice_fields_without_mailbox_schema(self):
        ocr_text = """ACME CORPORATION
INVOICE
Invoice Number: INV-2026-11
Invoice Date: 11/24/2026
Due Date: 12/24/2026
Supplier: ACME CORPORATION
Subtotal: $1,000.00
Sales Tax: $80.00
Grand Total: $1,080.00
Currency: USD
"""
        extracted = main.heuristic_extraction(ocr_text, [], [])
        self.assertEqual(extracted["fields"]["invoice_number"], "INV-2026-11")
        self.assertEqual(extracted["fields"]["invoice_date"], "11/24/2026")
        self.assertEqual(extracted["fields"]["due_date"], "12/24/2026")
        self.assertEqual(extracted["fields"]["supplier_name"], "ACME CORPORATION")
        self.assertEqual(extracted["fields"]["total_amount"], "$1,080.00")
        self.assertEqual(extracted["fields"]["currency"], "USD")

    def test_ollama_retries_once_with_compact_prompt_after_repeat_error(self):
        request = main.httpx.Request("POST", "http://ollama:11434/api/chat")
        failed_response = main.httpx.Response(
            500, text='{"error":"prediction aborted, token repeat limit reached"}', request=request
        )
        good_response = main.httpx.Response(200, json={"message": {"content": json.dumps({
            "document_type": "Invoice", "fields": {"Invoice number": "INV-RETRY"},
            "tables": [], "confidence": 0.8, "notes": [],
        })}}, request=request)
        setting = main.AISetting(model="qwen2.5:1.5b", base_url="http://ollama:11434")
        with patch.object(main.httpx, "post", side_effect=[failed_response, good_response]) as post:
            result = main.call_ollama(setting, "Extract fields\nDOCUMENT TEXT:\n" + ("invoice text " * 500), [])
        self.assertEqual(result["fields"]["Invoice number"], "INV-RETRY")
        self.assertEqual(post.call_count, 2)
        retry_payload = post.call_args.kwargs["json"]
        self.assertEqual(retry_payload["options"]["num_predict"], 256)
        self.assertEqual(retry_payload["options"]["repeat_penalty"], 1.12)
        self.assertEqual(post.call_args.kwargs["timeout"].read, 12)
        self.assertLess(len(retry_payload["messages"][0]["content"]), 8000)

    def test_unassigned_image_uses_default_invoice_fields_after_ollama_repeat_error(self):
        headers = self.create_user("image-fallback")
        ocr_text = """Acme Corporation\nINVOICE\nInvoice Number: AC-2026-09\nInvoice Date: 11/24/2026\nGrand Total: INR 1250.00\n"""
        with patch.object(main, "extract_file_content", return_value=(ocr_text, [], 1, [])), \
             patch.object(main, "call_ollama", side_effect=RuntimeError("Ollama token repeat limit reached")):
            uploaded = self.client.post("/api/documents/upload", headers=headers,
                files={"files": ("invoice.png", b"fake-image-bytes", "image/png")})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        document = uploaded.json()[0]
        self.assertEqual(document["status"], "Review")
        self.assertEqual(document["extracted"]["fields"]["invoice_number"], "AC-2026-09")
        self.assertEqual(document["extracted"]["fields"]["total_amount"], "INR 1250.00")

    def test_ollama_timeout_returns_document_to_review(self):
        headers = self.create_user("timeout")
        mailbox = self.client.post("/api/mailboxes", headers=headers, json={
            "name": "Timeout invoices", "fields": ["Invoice number", "Total amount"],
        })
        with patch.object(main, "call_ollama", side_effect=RuntimeError("Ollama did not finish within 120s.")):
            uploaded = self.client.post("/api/documents/upload", headers=headers,
                data={"mailbox_id": mailbox.json()["id"]},
                files={"files": ("invoice.txt", b"Invoice number: INV-9\nTotal: 125.00", "text/plain")})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        document = uploaded.json()[0]
        self.assertEqual(document["status"], "Review")
        self.assertIn("Ollama did not finish", document["processing_error"])
        self.assertNotEqual(document["status"], "Processing")


    def test_sample_us_invoice_pdf_extracts_correct_totals_parties_and_line_items(self):
        fixture = Path(__file__).parent / "fixtures" / "us_sample_invoice.pdf"
        text, _images, pages, notes = main.extract_file_content(fixture, ".pdf")
        blocks = main.extract_pdf_layout_blocks(fixture, ".pdf")
        extracted = main.heuristic_extraction(text, main.DEFAULT_INVOICE_FIELD_DEFINITIONS, notes, blocks)
        fields = extracted["fields"]
        self.assertEqual(pages, 1)
        self.assertEqual(fields["invoice_number"], "PP-2026-1084")
        self.assertEqual(fields["invoice_date"], "November 24, 2026")
        self.assertEqual(fields["due_date"], "December 24, 2026")
        self.assertEqual(fields["supplier_name"], "Pine & Peak Digital Solutions, LLC")
        self.assertEqual(fields["bill_to_contact"], "Jordan Ellis")
        self.assertEqual(fields["bill_to_name"], "Cedar Valley Outfitters, Inc")
        self.assertEqual(fields["purchase_order_number"], "PO-77831")
        self.assertEqual(fields["subtotal"], "$4,500.00")
        self.assertEqual(fields["tax_amount"], "$360.00")
        self.assertEqual(fields["total_amount"], "$4,860.00")
        self.assertEqual(fields["amount_due"], "$4,860.00")
        self.assertEqual(fields["bank_account"], "000123456789")
        rows = extracted["tables"][0]["rows"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1]["description"], "Content migration and page setup")
        self.assertEqual(rows[1]["quantity"], "12")
        self.assertEqual(rows[1]["unit"], "hrs")
        self.assertEqual(rows[1]["line_total"], "$1,140.00")
        self.assertTrue(any("fictional/sample" in note.lower() for note in extracted["notes"]))


    def test_real_pdf_upload_keeps_layout_values_when_model_returns_bad_values(self):
        headers = self.create_user("real-pdf-invoice")
        fixture = Path(__file__).parent / "fixtures" / "us_sample_invoice.pdf"
        bad_model_result = {
            "document_type": "Invoice",
            "fields": {
                "invoice_number": "PP-2026-9999",
                "total_amount": "1",
                "project_reference": "PP-2026-1084",
            },
            "tables": [], "confidence": 0.99, "notes": [],
        }
        with patch.object(main, "call_ollama", return_value=bad_model_result) as model_call:
            with fixture.open("rb") as invoice_file:
                uploaded = self.client.post(
                    "/api/documents/upload", headers=headers,
                    files={"files": ("us_sample_invoice.pdf", invoice_file, "application/pdf")},
                )
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        model_call.assert_called_once()
        document = uploaded.json()[0]
        fields = document["extracted"]["fields"]
        self.assertEqual(document["status"], "Processed")
        self.assertEqual(fields["invoice_number"], "PP-2026-1084")
        self.assertEqual(fields["total_amount"], "$4,860.00")
        self.assertEqual(fields["subtotal"], "$4,500.00")
        self.assertEqual(fields["tax_amount"], "$360.00")
        self.assertEqual(len(document["extracted"]["tables"][0]["rows"]), 4)
        self.assertIn("source validation", document["engine"].lower())

    def test_compact_prompt_does_not_ask_model_to_emit_empty_invoice_schema(self):
        fixture = Path(__file__).parent / "fixtures" / "us_sample_invoice.pdf"
        text, _images, _pages, notes = main.extract_file_content(fixture, ".pdf")
        blocks = main.extract_pdf_layout_blocks(fixture, ".pdf")
        local = main.heuristic_extraction(text, main.DEFAULT_INVOICE_FIELD_DEFINITIONS, notes, blocks)
        missing = [item for item in main.DEFAULT_INVOICE_FIELD_DEFINITIONS if not local["fields"].get(item["name"])]
        prompt = main.build_prompt(
            fixture.name, text, missing[:10], "", "text", include_tables=False,
            known_field_names=[key for key, value in local["fields"].items() if value],
        )
        self.assertIn("Do not add empty keys", prompt)
        self.assertIn("Already captured locally", prompt)
        self.assertNotIn('"invoice_number": ""', prompt)
        self.assertLess(len(prompt), 5_000)

    def test_ai_merge_does_not_overwrite_source_grounded_total_with_wrong_value(self):
        source = "Invoice Number: INV-7\nSubtotal: $100.00\nSales Tax: $8.00\nTOTAL DUE\n$108.00"
        local = main.heuristic_extraction(source, [], [])
        ai = {"document_type": "Invoice", "fields": {"total_amount": "1", "invoice_number": "WRONG-1", "project_reference": "INV-7"}, "tables": [], "confidence": 0.99, "notes": []}
        merged = main.merge_extractions(local, ai, source, [])
        self.assertEqual(merged["fields"]["total_amount"], "$108.00")
        self.assertEqual(merged["fields"]["invoice_number"], "INV-7")
        self.assertNotIn("project_reference", merged["fields"])

    def test_settings_secret_is_not_returned(self):
        headers = self.create_user("settings")
        saved = self.client.put("/api/settings/ai", headers=headers, json={
            "provider": "gemini", "model": "gemini-3.8-flash",
            "base_url": "http://localhost:11434", "api_key": "test-secret-key-value",
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()["key_configured"])
        self.assertNotIn("api_key", saved.json())
        setting = self.client.get("/api/settings/ai", headers=headers)
        self.assertNotIn("test-secret-key-value", setting.text)

    def test_auth_and_tenant_isolation(self):
        first = self.create_user("first")
        mailbox = self.client.post("/api/mailboxes", headers=first, json={"name": "Private inbox", "fields": ["Reference"]})
        self.assertEqual(mailbox.status_code, 201)
        second = self.create_user("second")
        self.assertEqual(self.client.get(f"/api/mailboxes", headers=second).json()[0]["name"], "General inbox")
        self.assertEqual(self.client.get("/api/mailboxes").status_code, 401)
        self.assertEqual(self.client.get(f"/api/mailboxes", headers=first).json()[1]["name"], "Private inbox")

    def test_frontend_and_api_docs_are_served(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Docly", home.text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/static/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/docs").status_code, 200)

    def test_workflow_toggle(self):
        headers = self.create_user("workflow")
        created = self.client.post("/api/workflows", headers=headers, json={"name": "Review queue", "description": "Flag low confidence results"})
        self.assertEqual(created.status_code, 201)
        changed = self.client.patch(f"/api/workflows/{created.json()['id']}", headers=headers, json={"enabled": False})
        self.assertEqual(changed.status_code, 200)
        self.assertFalse(changed.json()["enabled"])


if __name__ == "__main__":
    unittest.main()
