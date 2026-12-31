from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
import hmac
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, func, or_, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
# The default database is a normal SQLite file inside the project folder.
# Docker Compose mounts ./data to /app/data so the same file is visible on Windows.
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'docly.db').as_posix()}")
ADMIN_EMAILS = {item.strip().lower() for item in os.getenv("ADMIN_EMAILS", "").split(",") if item.strip()}
JWT_SECRET = os.getenv("JWT_SECRET", "change-this-secret-before-deploying")
JWT_ALGORITHM = "HS256"
TOKEN_HOURS = 24
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "20")) * 1024 * 1024

# Low-resource defaults for the user's 16 GB RAM, CPU-only Windows PC.
# Qwen2.5:1.5B is a text model; scanned pages are OCR'd locally with Tesseract.
# All values can be overridden with environment variables when needed.
def env_int(name: str, default: int, minimum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


# SMTP is used for passwordless email sign-in. There is intentionally no
# recipient-domain allowlist: any syntactically valid email address is accepted.
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = env_int("SMTP_PORT", 587, 1)
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", "").strip()
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "Docly").strip() or "Docly"
SMTP_USE_SSL = os.getenv("SMTP_USE_SSL", "false").strip().lower() in {"1", "true", "yes", "on"}
SMTP_STARTTLS = os.getenv("SMTP_STARTTLS", "true").strip().lower() in {"1", "true", "yes", "on"}
SMTP_TIMEOUT_SECONDS = env_int("SMTP_TIMEOUT_SECONDS", 20, 5)
OTP_EXPIRE_MINUTES = env_int("OTP_EXPIRE_MINUTES", 10, 3)
OTP_RESEND_SECONDS = env_int("OTP_RESEND_SECONDS", 60, 30)
OTP_MAX_PER_HOUR = env_int("OTP_MAX_PER_HOUR", 5, 1)
OTP_MAX_PER_IP_PER_HOUR = env_int("OTP_MAX_PER_IP_PER_HOUR", 30, 5)
OTP_MAX_ATTEMPTS = env_int("OTP_MAX_ATTEMPTS", 5, 3)
logger = logging.getLogger("docly.auth")


MAX_TEXT_CHARS = env_int("MAX_TEXT_CHARS", 5_000, 1_000)
DEFAULT_INVOICE_FIELD_DEFINITIONS = [
    {"name": "invoice_number", "description": "The invoice number or identifier", "type": "text"},
    {"name": "invoice_date", "description": "The date when the invoice was issued", "type": "date"},
    {"name": "due_date", "description": "The payment due date", "type": "date"},
    {"name": "purchase_order_number", "description": "Purchase order or PO number referenced by the invoice", "type": "text"},
    {"name": "place_of_supply", "description": "Place or state of supply mentioned on the invoice", "type": "text"},
    {"name": "supplier_name", "description": "Legal or trading name of the supplier or seller", "type": "text"},
    {"name": "supplier_proprietor", "description": "Proprietor, owner or authorised person named on the invoice", "type": "text"},
    {"name": "supplier_gstin", "description": "Supplier GSTIN or tax registration number", "type": "text"},
    {"name": "supplier_pan", "description": "Supplier PAN or tax identification number", "type": "text"},
    {"name": "supplier_address", "description": "Full supplier billing or registered address", "type": "text"},
    {"name": "supplier_state_code", "description": "Supplier state code, if printed", "type": "text"},
    {"name": "supplier_state", "description": "Supplier state or province", "type": "text"},
    {"name": "supplier_email", "description": "Supplier contact email address", "type": "email"},
    {"name": "supplier_phone", "description": "Supplier contact telephone number", "type": "phone"},
    {"name": "bill_to_name", "description": "Customer or recipient name in the Bill To section", "type": "text"},
    {"name": "bill_to_gstin", "description": "Customer GSTIN or tax registration number", "type": "text"},
    {"name": "bill_to_address", "description": "Customer billing address", "type": "text"},
    {"name": "ship_to_address", "description": "Delivery or Ship To address, if present", "type": "text"},
    {"name": "currency", "description": "Currency code or symbol, such as INR, USD or ₹", "type": "text"},
    {"name": "subtotal", "description": "Total before taxes, discounts and final charges", "type": "number"},
    {"name": "discount_amount", "description": "Total discount shown on the invoice", "type": "number"},
    {"name": "taxable_amount", "description": "Amount on which tax is calculated", "type": "number"},
    {"name": "cgst_amount", "description": "Central GST amount", "type": "number"},
    {"name": "sgst_amount", "description": "State GST amount", "type": "number"},
    {"name": "igst_amount", "description": "Integrated GST amount", "type": "number"},
    {"name": "cess_amount", "description": "Cess amount, if present", "type": "number"},
    {"name": "tax_amount", "description": "Total tax amount when individual tax components are not stated", "type": "number"},
    {"name": "shipping_amount", "description": "Shipping, freight or delivery charges", "type": "number"},
    {"name": "round_off", "description": "Rounding adjustment shown on the invoice", "type": "number"},
    {"name": "total_amount", "description": "Final invoice total including taxes and charges", "type": "number"},
    {"name": "amount_paid", "description": "Amount already paid, if shown", "type": "number"},
    {"name": "amount_due", "description": "Outstanding balance or amount due", "type": "number"},
    {"name": "payment_terms", "description": "Payment terms or credit period", "type": "text"},
    {"name": "bank_account", "description": "Supplier bank account number, if printed", "type": "text"},
    {"name": "bank_ifsc", "description": "Supplier bank IFSC or routing code", "type": "text"},
]
DEFAULT_EXTRACTION_FIELDS = [field["name"] for field in DEFAULT_INVOICE_FIELD_DEFINITIONS]
ALLOWED_FIELD_TYPES = {"text", "date", "number", "currency", "email", "phone", "boolean"}
OLLAMA_DEFAULT_MODEL = os.getenv("OLLAMA_DEFAULT_MODEL", "qwen2.5:1.5b").strip() or "qwen2.5:1.5b"
OLLAMA_TIMEOUT_SECONDS = env_int("OLLAMA_TIMEOUT_SECONDS", 30, 10)
OLLAMA_RETRY_TIMEOUT_SECONDS = env_int("OLLAMA_RETRY_TIMEOUT_SECONDS", 12, 5)
OLLAMA_NUM_CTX = env_int("OLLAMA_NUM_CTX", 4_096, 2_048)
OLLAMA_NUM_PREDICT = env_int("OLLAMA_NUM_PREDICT", 512, 256)
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "5m").strip() or "5m"
ALLOWED_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp",
    ".docx", ".xlsx", ".csv", ".txt", ".md", ".eml", ".html", ".htm",
    ".xml", ".pptx", ".rtf",
}

engine_options: dict[str, Any] = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    workspace_name: Mapped[str] = mapped_column(String(120), default="My workspace")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailOTP(Base):
    __tablename__ = "email_otps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    request_ip: Mapped[str] = mapped_column(String(64), default="", index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=False))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)


class Mailbox(Base):
    __tablename__ = "mailboxes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    email_address: Mapped[str] = mapped_column(String(255), default="")
    fields_json: Mapped[str] = mapped_column(Text, default="[]")
    instructions: Mapped[str] = mapped_column(Text, default="")
    engine_mode: Mapped[str] = mapped_column(String(20), default="auto")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    mailbox_id: Mapped[str | None] = mapped_column(ForeignKey("mailboxes.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), default="")  # legacy column retained for existing Docly databases
    stored_name: Mapped[str] = mapped_column(String(255), default="")
    original_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(255), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(40), default="Review")
    confidence: Mapped[float] = mapped_column(Float, default=0)
    extracted_data: Mapped[str] = mapped_column(Text, default="{}")
    engine_used: Mapped[str] = mapped_column(String(100), default="Text extraction")
    processing_error: Mapped[str] = mapped_column(Text, default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Template(Base):
    __tablename__ = "templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    fields_json: Mapped[str] = mapped_column(Text, default="[]")
    instructions: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    trigger_json: Mapped[str] = mapped_column(Text, default="{}")
    action_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AISetting(Base):
    __tablename__ = "ai_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(20), default="ollama")
    model: Mapped[str] = mapped_column(String(120), default=OLLAMA_DEFAULT_MODEL)
    base_url: Mapped[str] = mapped_column(String(500), default="http://localhost:11434")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


app = FastAPI(title="Docly Document Intelligence API", version="2.2.0", description="Document ingestion, extraction, review and export API. See /docs.")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def password_hash(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt, expected = encoded.split("$", 2)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240_000).hex()
        if secrets.compare_digest(actual, expected):
            return True
        # Accept hashes created by the original Docly prototype (120k rounds).
        legacy = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
        return secrets.compare_digest(legacy, expected)
    except ValueError:
        return False


def cipher() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256((JWT_SECRET + "|docly-ai-settings").encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return cipher().encrypt(value.encode()).decode() if value else ""


def decrypt_secret(value: str) -> str:
    if not value:
        return ""
    try:
        return cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        return ""


def create_token(user_id: str) -> str:
    # The auth claim invalidates legacy password-session tokens after the OTP migration.
    return jwt.encode({"sub": user_id, "auth": "email_otp", "exp": utcnow() + timedelta(hours=TOKEN_HOURS)}, JWT_SECRET, algorithm=JWT_ALGORITHM)


def is_admin_user(user: User) -> bool:
    return user.email.strip().lower() in ADMIN_EMAILS


def current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(authorization.split(" ", 1)[1], JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = payload["sub"]
        if payload.get("auth") != "email_otp":
            raise jwt.InvalidTokenError("Email OTP authentication is required")
    except (jwt.InvalidTokenError, KeyError):
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Account not found")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Administrator access is required. Add your login email to ADMIN_EMAILS in .env and restart Docly.")
    return user


class OTPRequest(BaseModel):
    email: EmailStr


class OTPVerifyRequest(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$", min_length=6, max_length=6)


class MailboxRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    fields: list[Any] = Field(default_factory=list, max_length=50)
    instructions: str = Field(default="", max_length=4000)
    engine_mode: str = "auto"


class TemplateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    fields: list[Any] = Field(default_factory=list, max_length=50)
    instructions: str = Field(default="", max_length=4000)


class WorkflowRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    enabled: bool = True


class WorkflowToggleRequest(BaseModel):
    enabled: bool


class AISettingRequest(BaseModel):
    provider: str
    model: str = Field(min_length=1, max_length=120)
    base_url: str = Field(default="http://localhost:11434", max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)


class DocumentUpdateRequest(BaseModel):
    extracted: dict[str, Any]
    status: str = "Processed"


def default_ai_settings(db: Session, user: User) -> AISetting:
    setting = db.scalar(select(AISetting).where(AISetting.user_id == user.id))
    if not setting:
        setting = AISetting(
            id=str(uuid.uuid4()), user_id=user.id, provider="ollama",
            model=OLLAMA_DEFAULT_MODEL,
            base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        )
        db.add(setting)
        db.commit()
        db.refresh(setting)
        return setting

    # Upgrade known previous Docly defaults to the new low-resource default.
    # Explicit alternative models/providers selected by the user are preserved.
    old_docly_defaults = {"qwen3:4b", "qwen3:8b", "qwen2.5:3b"}
    if setting.provider == "ollama" and setting.model.strip().lower() in old_docly_defaults:
        setting.model = OLLAMA_DEFAULT_MODEL
        db.commit()
        db.refresh(setting)
    return setting


def create_workspace_defaults(db: Session, user: User) -> None:
    existing_mailboxes = db.scalars(select(Mailbox).where(Mailbox.user_id == user.id)).all()
    if not existing_mailboxes:
        db.add(Mailbox(
            id=str(uuid.uuid4()), user_id=user.id, name="General inbox", email_address="",
            description="Upload documents here to start extracting information.",
            fields_json=json.dumps(DEFAULT_INVOICE_FIELD_DEFINITIONS),
            instructions="Extract the requested values exactly as they appear. Do not guess missing information.",
            engine_mode="auto",
        ))
    else:
        # Upgrade only the untouched starter schema from older Docly versions.
        # User-customised mailboxes are preserved exactly as saved.
        legacy_starter = ["Document type", "Document date", "Reference number", "Supplier or sender", "Total amount"]
        for mailbox in existing_mailboxes:
            if mailbox.name == "General inbox":
                try:
                    stored = json.loads(mailbox.fields_json or "[]")
                except json.JSONDecodeError:
                    stored = []
                if stored == legacy_starter:
                    mailbox.fields_json = json.dumps(DEFAULT_INVOICE_FIELD_DEFINITIONS)
                    db.add(mailbox)
    default_ai_settings(db, user)
    db.commit()


def parse_json_response(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        if start < 0:
            raise ValueError("The AI model did not return a JSON object.")
        value, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(value, dict):
        raise ValueError("The AI model response must be a JSON object.")
    return value


def extraction_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "document_type": {"type": "string"},
            "fields": {"type": "object", "additionalProperties": {"type": "string"}},
            "tables": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "object", "additionalProperties": {"type": "string"}}},
                    },
                    "required": ["name", "columns", "rows"],
                },
            },
            "confidence": {"type": "number"},
            "notes": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["document_type", "fields", "tables", "confidence", "notes"],
    }


def normalise_field_definitions(raw_fields: Any, *, use_invoice_defaults: bool = False) -> list[dict[str, str]]:
    """Accept both old string field arrays and the newer name/description/type schema."""
    source = raw_fields if isinstance(raw_fields, list) else []
    if not source and use_invoice_defaults:
        source = DEFAULT_INVOICE_FIELD_DEFINITIONS
    defaults = {item["name"]: item for item in DEFAULT_INVOICE_FIELD_DEFINITIONS}
    output: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in source[:50]:
        if isinstance(item, str):
            name = item.strip()
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            default = defaults.get(slug, {})
            description = str(default.get("description") or "")
            field_type = str(default.get("type") or "text")
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("key") or item.get("label") or "").strip()
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            default = defaults.get(slug, {})
            description = str(item.get("description") or default.get("description") or "").strip()
            field_type = str(item.get("type") or default.get("type") or "text").strip().lower()
        else:
            continue
        if not name:
            continue
        name = name[:100]
        dedupe_key = name.casefold()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        if field_type not in ALLOWED_FIELD_TYPES:
            field_type = "text"
        output.append({"name": name, "description": description[:240], "type": field_type})
    return output


def field_names(field_definitions: list[dict[str, str]]) -> list[str]:
    return [item["name"] for item in field_definitions]


def normalise_extraction(raw: dict[str, Any], requested_fields: list[Any] | None = None) -> dict[str, Any]:
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    definitions = normalise_field_definitions(requested_fields, use_invoice_defaults=not bool(requested_fields)) if requested_fields is not None else []
    # Small models sometimes omit empty values. Keep the complete schema stable so
    # exports and downstream automations always receive the same field set.
    if definitions:
        for definition in definitions:
            fields.setdefault(definition["name"], "")
    tables = raw.get("tables") if isinstance(raw.get("tables"), list) else []
    safe_tables = []
    for table in tables[:30]:
        if not isinstance(table, dict):
            continue
        columns = table.get("columns") if isinstance(table.get("columns"), list) else []
        rows = table.get("rows") if isinstance(table.get("rows"), list) else []
        safe_tables.append({
            "name": str(table.get("name") or "Line items")[:100],
            "columns": [str(c)[:100] for c in columns[:50]],
            "rows": [{str(k)[:100]: str(v)[:2000] for k, v in row.items()} for row in rows[:100] if isinstance(row, dict)],
        })
    try:
        confidence = float(raw.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    if confidence > 1:
        confidence = confidence / 100
    confidence = max(0, min(1, confidence))
    notes = raw.get("notes") if isinstance(raw.get("notes"), list) else []
    return {
        "document_type": str(raw.get("document_type") or "Unknown document")[:120],
        "fields": {str(k)[:120]: ("" if v is None else str(v)[:4000]) for k, v in fields.items()},
        "tables": safe_tables,
        "confidence": confidence,
        "notes": [str(n)[:500] for n in notes[:30]],
    }


def build_prompt(
    filename: str,
    text: str,
    fields: list[Any],
    instructions: str,
    mode: str,
    *,
    include_tables: bool = False,
    known_field_names: list[str] | None = None,
) -> str:
    """Build a concise, adaptive prompt for small local models.

    Do not ask a 1.5B model to emit dozens of empty fields. It should return only
    values it can actually see; deterministic/layout extraction fills the stable
    schema and protects reliable values from model overwrites.
    """
    definitions = normalise_field_definitions(fields, use_invoice_defaults=False)
    descriptions = [
        {"name": item["name"], "description": item["description"], "type": item["type"]}
        for item in definitions if item.get("description")
    ]
    invoice_like = bool(re.search(r"\b(invoice|bill|tax invoice)\b", text, re.I))
    if invoice_like:
        priority = {
            "invoice_number", "invoice_date", "due_date", "supplier_name", "supplier_ein",
            "supplier_gstin", "supplier_tax_id", "supplier_address", "supplier_email",
            "supplier_phone", "bill_to_name", "bill_to_address", "purchase_order_number",
            "currency", "subtotal", "discount_amount", "tax_amount", "total_amount",
            "payment_terms", "customer_id", "project_reference",
        }
        selected = [d for d in definitions if re.sub(r"[^a-z0-9]+", "_", d["name"].lower()).strip("_") in priority]
        custom = [d for d in definitions if d not in selected][:3]
        selected = (selected[:7] + custom)[:10]
    else:
        selected = definitions[:8]
    selected_descriptions = [
        {"name": d["name"], "description": d["description"], "type": d["type"]}
        for d in selected if d.get("description")
    ]
    table_instruction = (
        '- If clear item rows are present, return at most 8 rows in a table named "Line items" with columns description, quantity, unit, unit_price, line_total.\n'
        if include_tables else
        '- Do not return line-item tables; Docly reads PDF table rows from the source layout.\n'
    )
    return f"""You are a careful document data extraction assistant.
Return one compact JSON object only, with keys document_type, fields, tables, confidence, notes.
Put only non-empty values that are explicitly visible in the document into fields. Do not add empty keys.
Use concise snake_case field names. Copy values faithfully; do not calculate, guess, or invent.
Do not confuse item quantities, account numbers, tax rates, page numbers, or line totals with invoice totals.
If a value is unclear, omit it and mention it briefly in notes.
{table_instruction}Confidence is 0 to 1 and must reflect evidence, not optimism.

File: {filename}
Document mode: {mode}
Requested field hints: {json.dumps(selected_descriptions, ensure_ascii=False)}
Mailbox instructions: {instructions or 'Choose only the most useful business fields for this document. Return only values supported by the source.'}
Already captured locally (do not repeat these keys): {json.dumps((known_field_names or [])[:30], ensure_ascii=False)}

SOURCE TEXT (use only this evidence):
{text[:MAX_TEXT_CHARS]}

JSON:"""


def call_ollama(setting: AISetting, prompt: str, images: list[str]) -> dict[str, Any]:
    """Call Ollama with a compact JSON response and one short recovery attempt."""
    base = setting.base_url.strip().rstrip("/") or "http://localhost:11434"
    model_name = setting.model.strip()

    def send(prompt_text: str, num_predict: int, timeout_seconds: int = OLLAMA_TIMEOUT_SECONDS) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [{
                "role": "user",
                "content": prompt_text,
                **({"images": images[:1]} if images else {}),
            }],
            "format": "json",
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "stream": False,
            "options": {
                "temperature": 0,
                "num_ctx": OLLAMA_NUM_CTX,
                "num_predict": num_predict,
                "repeat_penalty": 1.12,
                "repeat_last_n": 96,
                "top_k": 20,
                "top_p": 0.85,
            },
        }
        if model_name.lower().startswith("qwen3"):
            payload["think"] = False
        response = httpx.post(
            f"{base}/api/chat",
            json=payload,
            timeout=httpx.Timeout(timeout_seconds, connect=8),
        )
        response.raise_for_status()
        body = response.json()
        result_text = body.get("message", {}).get("content", "")
        if not result_text:
            raise ValueError("Ollama returned an empty response. Check that the selected model is installed and supports chat.")
        # A length stop commonly means the model was asked for too much JSON.
        if body.get("done_reason") == "length":
            raise ValueError("Ollama reached its output-token limit before completing JSON.")
        return parse_json_response(result_text)

    try:
        return send(prompt, min(OLLAMA_NUM_PREDICT, 512))
    except httpx.ConnectError as exc:
        raise RuntimeError(f"Could not connect to Ollama at {base}. Start Ollama and confirm its URL.") from exc
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:700]
        retryable = exc.response.status_code == 500 and any(
            phrase in detail.lower() for phrase in ("token repeat limit reached", "prediction aborted")
        )
        if not retryable:
            raise RuntimeError(f"Ollama request failed ({exc.response.status_code}): {detail}") from exc
        first_error = detail
    except (ValueError, json.JSONDecodeError) as exc:
        first_error = str(exc)
    except httpx.TimeoutException as exc:
        raise RuntimeError(
            f"Ollama did not finish within {OLLAMA_TIMEOUT_SECONDS}s. Use qwen2.5:1.5b in Auto/Text mode, "
            "or reduce long source documents."
        ) from exc

    # Retry once with a compact excerpt and a small output budget. Do not retry
    # full-length prompts on a CPU-only machine.
    source_marker = "SOURCE TEXT (use only this evidence):"
    header, marker, source_text = prompt.partition(source_marker)
    compact_prompt = (
        header[:2200]
        + "\nReturn a short JSON object. Only include a maximum of 12 populated fields. "
          "Do not repeat source text. Omit unclear values. Use tables: [].\n"
        + (marker + source_text[:2200] if marker else prompt[:4400])
        + "\nJSON:"
    )
    try:
        return send(compact_prompt, min(256, OLLAMA_NUM_PREDICT), OLLAMA_RETRY_TIMEOUT_SECONDS)
    except Exception as retry_exc:
        raise RuntimeError(
            "The local model did not return complete JSON after one short retry. "
            "Docly retained source-grounded local extraction; try qwen2.5:3b if this happens on many files."
        ) from retry_exc


def ollama_model_supports_vision(model_name: str) -> bool:
    """Best-effort check for Ollama model families with image input support."""
    name = (model_name or "").strip().lower()
    vision_markers = (
        "qwen3-vl", "qwen2.5vl", "gemma3", "llava", "llama3.2-vision",
        "minicpm-v", "moondream", "granite3.2-vision",
    )
    return any(marker in name for marker in vision_markers)


def call_gemini(setting: AISetting, prompt: str, images: list[tuple[str, str]]) -> dict[str, Any]:
    api_key = decrypt_secret(setting.api_key_encrypted)
    if not api_key:
        raise RuntimeError("Gemini API key is missing. Add your key in Settings → AI provider.")
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for mime_type, image_b64 in images[:8]:
        parts.append({"type": "image", "data": image_b64, "mime_type": mime_type})
    payload = {
        "model": setting.model,
        "input": parts,
        "response_format": {"type": "text", "mime_type": "application/json", "schema": extraction_schema()},
    }
    try:
        response = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json", "Api-Revision": "2026-05-20"},
            json=payload,
            timeout=httpx.Timeout(240, connect=15),
        )
        response.raise_for_status()
        body = response.json()
        output_text = body.get("output_text")
        if not output_text:
            for step in body.get("steps", []):
                for content in step.get("content", []):
                    if content.get("type") == "text":
                        output_text = content.get("text")
                        break
                if output_text:
                    break
        if not output_text:
            raise ValueError("Gemini returned no text output.")
        return parse_json_response(output_text)
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("error", {}).get("message", exc.response.text[:700])
        except Exception:
            detail = exc.response.text[:700]
        raise RuntimeError(f"Gemini API request failed ({exc.response.status_code}): {detail}") from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError("Gemini request timed out. Try a shorter document.") from exc


def ocr_image(image_bytes: bytes) -> str:
    try:
        from PIL import Image
        import pytesseract
        image = Image.open(io.BytesIO(image_bytes))
        return pytesseract.image_to_string(image).strip()
    except ImportError:
        return ""
    except Exception:
        return ""


def extract_file_content(path: Path, extension: str, include_visual: bool = False) -> tuple[str, list[tuple[str, str]], int, list[str]]:
    """Return extracted text, multimodal image pages, page count, and non-fatal notes."""
    text_parts: list[str] = []
    images: list[tuple[str, str]] = []
    notes: list[str] = []
    pages = 0
    raw = path.read_bytes()

    if extension == ".pdf":
        try:
            import fitz
            with fitz.open(path) as pdf:
                pages = len(pdf)
                for page_index, page in enumerate(pdf):
                    if page_index >= 30:
                        notes.append("Only the first 30 pages were analysed in this run.")
                        break
                    page_text = page.get_text("text").strip()
                    if page_text:
                        text_parts.append(f"[Page {page_index + 1}]\n{page_text}")
                    needs_ocr = len(page_text) < 45
                    needs_vision_image = include_visual and page_index < 4
                    if needs_ocr or needs_vision_image:
                        pix = page.get_pixmap(matrix=fitz.Matrix(1.25, 1.25), alpha=False)
                        image_bytes = pix.tobytes("jpeg")
                        if needs_vision_image:
                            images.append(("image/jpeg", base64.b64encode(image_bytes).decode("ascii")))
                        if needs_ocr:
                            ocr_text = ocr_image(image_bytes)
                            if ocr_text:
                                text_parts.append(f"[OCR page {page_index + 1}]\n{ocr_text}")
        except ImportError:
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(path))
                pages = len(reader.pages)
                for page_index, page in enumerate(reader.pages[:30]):
                    page_text = (page.extract_text() or "").strip()
                    if page_text:
                        text_parts.append(f"[Page {page_index + 1}]\n{page_text}")
                if not text_parts:
                    notes.append("Install PyMuPDF to process scanned PDF pages visually.")
            except Exception as exc:
                raise ValueError(f"Could not read this PDF: {exc}") from exc
        except Exception as exc:
            raise ValueError(f"Could not read this PDF: {exc}") from exc

    elif extension in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}:
        pages = 1
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp"}[extension]
        if include_visual:
            images.append((mime, base64.b64encode(raw).decode("ascii")))
        ocr_text = ocr_image(raw)
        if ocr_text:
            text_parts.append(ocr_text)
        else:
            notes.append("No OCR text was available; visual extraction requires a vision-capable model.")

    elif extension == ".docx":
        from docx import Document as DocxDocument
        doc = DocxDocument(path)
        pages = 1
        text_parts.extend(p.text for p in doc.paragraphs if p.text.strip())
        for table_index, table in enumerate(doc.tables, 1):
            text_parts.append(f"[Table {table_index}]")
            for row in table.rows:
                text_parts.append(" | ".join(cell.text.strip() for cell in row.cells))

    elif extension == ".xlsx":
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        pages = len(workbook.worksheets)
        for sheet in workbook.worksheets[:12]:
            text_parts.append(f"[Sheet: {sheet.title}]")
            for row in sheet.iter_rows(min_row=1, max_row=500, values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(values):
                    text_parts.append(" | ".join(values))
        workbook.close()

    elif extension == ".pptx":
        from pptx import Presentation
        presentation = Presentation(path)
        pages = len(presentation.slides)
        for slide_number, slide in enumerate(presentation.slides, 1):
            texts = [shape.text for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip()]
            if texts:
                text_parts.append(f"[Slide {slide_number}]\n" + "\n".join(texts))

    elif extension == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(raw)
        pages = 1
        text_parts.append(f"From: {message.get('from', '')}\nTo: {message.get('to', '')}\nSubject: {message.get('subject', '')}\nDate: {message.get('date', '')}")
        body = message.get_body(preferencelist=("plain", "html"))
        if body:
            body_content = body.get_content()
            if body.get_content_type() == "text/html":
                body_content = re.sub(r"<[^>]+>", " ", body_content)
            text_parts.append(str(body_content))
        if list(message.iter_attachments()):
            notes.append("Email attachments are not unpacked yet. Upload the attachment files separately.")

    elif extension == ".csv":
        pages = 1
        decoded = raw.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(decoded[:4096])
        except csv.Error:
            dialect = csv.excel
        for row in csv.reader(io.StringIO(decoded), dialect):
            text_parts.append(" | ".join(row))

    elif extension in {".txt", ".md", ".html", ".htm", ".xml", ".rtf"}:
        pages = 1
        decoded = raw.decode("utf-8-sig", errors="replace")
        if extension in {".html", ".htm", ".xml"}:
            decoded = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", decoded, flags=re.I | re.S)
            decoded = re.sub(r"<[^>]+>", " ", decoded)
            decoded = html.unescape(decoded)
        if extension == ".rtf":
            decoded = re.sub(r"\\'[0-9a-fA-F]{2}", " ", decoded)
            decoded = re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]", " ", decoded)
        text_parts.append(decoded)

    text = "\n".join(part for part in text_parts if part).strip()
    if len(text) > MAX_TEXT_CHARS:
        notes.append(f"Text was capped at {MAX_TEXT_CHARS:,} characters to keep local CPU extraction responsive; later content may not have been analysed.")
    if not text and not images:
        notes.append("No readable text was found in this file. Try OCR or a vision model.")
    return text[:MAX_TEXT_CHARS], images, pages, notes


def extract_pdf_layout_blocks(path: Path, extension: str) -> list[tuple[float, float, float, float, str]]:
    """Return text blocks with their page coordinates for layout-aware PDF parsing."""
    if extension != ".pdf":
        return []
    try:
        import fitz
        blocks: list[tuple[float, float, float, float, str]] = []
        with fitz.open(path) as pdf:
            for page in pdf[:30]:
                for block in page.get_text("blocks", sort=True):
                    x0, y0, x1, y1, block_text, *_ = block
                    clean = str(block_text or "").strip()
                    if clean:
                        blocks.append((float(x0), float(y0), float(x1), float(y1), clean))
        return blocks
    except Exception:
        return []


def _clean_block_lines(blocks: list[tuple[float, float, float, float, str]], x_min: float, x_max: float, y_min: float, y_max: float) -> list[str]:
    result: list[str] = []
    for x0, y0, _x1, _y1, content in sorted(blocks, key=lambda item: (item[1], item[0])):
        if x_min <= x0 < x_max and y_min <= y0 < y_max:
            for line in content.splitlines():
                line = re.sub(r"\s+", " ", line).strip()
                if line and line.upper() not in {"SELLER", "BILL TO", "SHIP TO"}:
                    result.append(line)
    return result


def parse_pdf_line_items(blocks: list[tuple[float, float, float, float, str]]) -> list[dict[str, str]]:
    """Read item rows from PDF text blocks, retaining row grouping and column order."""
    if not blocks:
        return []
    start_y = min((b[1] for b in blocks if "ITEMIZED CHARGES" in b[4].upper() or "LINE ITEMS" in b[4].upper()), default=0)
    end_y = min((b[1] for b in blocks if re.search(r"\bsubtotal\b", b[4], re.I) and b[1] > start_y), default=10_000)
    rows: list[dict[str, str]] = []
    money_re = re.compile(r"(?:USD\s*)?[$€£₹]?\s*\d[\d,]*(?:\.\d{2})")
    for _x0, y0, _x1, _y1, content in sorted(blocks, key=lambda item: item[1]):
        if not (start_y < y0 < end_y):
            continue
        lines = [re.sub(r"\s+", " ", line).strip() for line in content.splitlines() if line.strip()]
        if len(lines) < 5 or not re.fullmatch(r"\d{1,3}", lines[0]):
            continue
        amounts = money_re.findall(content)
        if len(amounts) < 2:
            continue
        description = lines[1]
        qty_line = next((line for line in lines[2:] if not money_re.search(line)), "")
        qty_match = re.match(r"(\d+(?:\.\d+)?)\s*(.*)$", qty_line)
        quantity = qty_match.group(1) if qty_match else qty_line
        unit = qty_match.group(2).strip() if qty_match else ""
        rows.append({
            "item_number": lines[0],
            "description": description,
            "quantity": quantity,
            "unit": unit,
            "unit_price": amounts[0].strip(),
            "line_total": amounts[-1].strip(),
        })
    return rows


def _first_match(pattern: str, text: str, flags: int = re.I | re.M) -> str:
    match = re.search(pattern, text, flags)
    return re.sub(r"\s+", " ", match.group(1)).strip(" \t:;,.|-") if match else ""


def _labelled_amount(text: str, labels: str) -> str:
    money = r"((?:USD|EUR|GBP|INR|AUD|CAD|JPY)?\s*[$€£₹]?\s*\d[\d,]*(?:\.\d{1,2})?)"
    return _first_match(rf"(?:^|\n)\s*(?:{labels})\s*[:：]?\s*(?:\([^\n)]*\)\s*)?\n?\s*{money}", text)


def heuristic_extraction(
    text: str,
    requested_fields: list[Any],
    notes: list[str],
    layout_blocks: list[tuple[float, float, float, float, str]] | None = None,
) -> dict[str, Any]:
    """Source-grounded local extraction for invoice metadata, totals and PDF item rows."""
    source = text[:MAX_TEXT_CHARS]
    definitions = normalise_field_definitions(requested_fields, use_invoice_defaults=not bool(requested_fields))
    lines = [re.sub(r"\s+", " ", line).strip() for line in source.splitlines() if line.strip()]
    date_pattern = r"(?:[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})"
    value_map: dict[str, str] = {}

    def put(key: str, value: str) -> None:
        value = re.sub(r"\s+", " ", str(value or "")).strip(" \t:;,.|-")
        if value:
            value_map[key] = value

    # Header fields: accept month-name dates as well as numeric dates.
    put("invoice_number", _first_match(r"\binvoice\s*(?:no\.?|number|#)\s*[:#-]?\s*([A-Z0-9][A-Z0-9/-]+)", source))
    put("invoice_date", _first_match(rf"\binvoice\s*date\s*[:#-]?\s*({date_pattern})", source))
    put("due_date", _first_match(rf"\bdue\s*date\s*[:#-]?\s*({date_pattern})", source))
    put("payment_terms", _first_match(r"\b(?:terms|payment terms)\s*[:：]?\s*([^\n]+)", source))
    put("currency", _first_match(r"\bcurrency\s*[:：]?\s*([A-Z]{3})\b", source) or _first_match(r"\b(USD|EUR|GBP|INR|AUD|CAD|JPY)\b", source))
    put("purchase_order_number", _first_match(r"\b(?:purchase\s*order|p\.?o\.?|po)\s*(?:no\.?|number|#)?\s*[:#-]?\s*([A-Z0-9][A-Z0-9/-]+)", source))
    put("supplier_email", _first_match(r"\b([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})\b", source))
    put("supplier_phone", _first_match(r"\bphone\s*[:：]?\s*(\+?\(?[0-9]{3}\)?[0-9() .-]{6,20})", source))
    put("supplier_website", _first_match(r"\b(www\.[A-Z0-9.-]+\.[A-Z]{2,})\b", source))

    # Read seller/bill-to/ship-to columns using PDF block coordinates. This is
    # substantially safer than asking a small model to infer three adjacent columns.
    if layout_blocks:
        seller_lines = _clean_block_lines(layout_blocks, 35, 205, 180, 270)
        bill_lines = _clean_block_lines(layout_blocks, 205, 385, 180, 275)
        ship_lines = _clean_block_lines(layout_blocks, 385, 590, 180, 270)
        if seller_lines:
            put("supplier_name", seller_lines[0])
            if len(seller_lines) >= 3:
                put("supplier_address", ", ".join(seller_lines[1:3]))
            put("supplier_ein", _first_match(r"\bEIN\s*[:#]?\s*([0-9-]{6,})", "\n".join(seller_lines)))
            state_line = next((line for line in seller_lines if ", USA" in line.upper() and not re.search(r"\d", line)), "")
            put("supplier_state", state_line)
        if bill_lines:
            put("bill_to_contact", bill_lines[0])
            if len(bill_lines) > 1:
                put("bill_to_name", bill_lines[1])
            if len(bill_lines) > 3:
                put("bill_to_address", ", ".join(bill_lines[2:4]))
            put("bill_to_email", _first_match(r"([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})", "\n".join(bill_lines)))
            put("bill_to_phone", _first_match(r"(\+?\(?[0-9]{3}\)?[0-9() .-]{6,20})", "\n".join(bill_lines)))
        if ship_lines:
            put("ship_to_name", ship_lines[0])
            if len(ship_lines) > 2:
                put("ship_to_address", ", ".join(ship_lines[1:3]))
            put("ship_to_attention", _first_match(r"\bAttn\.?\s*[:：]?\s*(.+)", "\n".join(ship_lines)))

    # Customer/reference row is frequently rendered as a 4-column block.
    for index, line in enumerate(lines):
        if line.casefold() == "customer id" and len(lines) >= index + 8:
            put("customer_id", lines[index + 4])
            put("purchase_order_number", lines[index + 5])
            put("project_reference", lines[index + 6])
            sales_line = lines[index + 7]
            put("sales_tax_rate", _first_match(r"([0-9]+(?:\.[0-9]+)?\s*%)", sales_line))
            break

    # Labelled invoice totals. Explicit TOTAL DUE has priority over generic total.
    put("subtotal", _labelled_amount(source, r"subtotal|sub total"))
    put("discount_amount", _labelled_amount(source, r"discount"))
    put("taxable_amount", _labelled_amount(source, r"taxable amount|taxable value"))
    put("tax_amount", _labelled_amount(source, r"sales tax(?:\s*\([^)]*\))?|total tax|tax amount|vat"))
    put("total_amount", _labelled_amount(source, r"total due|grand total|invoice total|total amount|amount due|balance due"))
    put("amount_paid", _labelled_amount(source, r"amount paid|paid amount|payment received"))
    put("amount_due", _labelled_amount(source, r"amount due|balance due|outstanding") or (value_map.get("total_amount", "") if re.search(r"\btotal due\b", source, re.I) else ""))
    put("sales_tax_rate", value_map.get("sales_tax_rate") or _first_match(r"(?:sales tax|tax)\s*\(([0-9]+(?:\.[0-9]+)?%)\)", source))
    put("amount_in_words", _first_match(r"\bamount in words\s*[:：]?\s*([^\n]+)", source))

    # Payment/bank section, with exact labels so policy terms do not leak in.
    put("bank_name", _first_match(r"\bBank\s*:\s*([^\n]+)", source))
    put("bank_account_name", _first_match(r"\bAccount Name\s*:\s*([^\n]+)", source))
    put("bank_account", _first_match(r"\bAccount Number\s*:\s*([0-9]{4,30})", source))
    put("bank_routing_number", _first_match(r"\bRouting Number\s*:\s*([0-9-]{4,30})", source))
    put("payment_methods", _first_match(r"\bPayment methods\s*:\s*([^\n]+)", source))
    put("remit_to", _first_match(r"\bRemit to\s*:\s*([^\n]+)", source))

    # Generic regex fallback for text/scan documents without layout blocks.
    generic_patterns = {
        "supplier_name": r"(?:supplier|vendor|seller|issued by|from)\s*[:：-]\s*([^\n]{2,120})",
        "supplier_gstin": r"(?:supplier\s*)?gstin\s*[:#-]?\s*([0-9A-Z]{15})",
        "supplier_pan": r"(?:supplier\s*)?pan\s*[:#-]?\s*([A-Z]{5}[0-9]{4}[A-Z])",
        "supplier_address": r"(?:supplier\s*)?(?:registered\s*)?address\s*[:：-]\s*([^\n]{5,180})",
        "bill_to_name": r"(?:bill to|billed to|customer name)\s*[:：-]\s*([^\n]{2,120})",
        "bill_to_address": r"(?:billing address|bill to address)\s*[:：-]\s*([^\n]{5,180})",
        "ship_to_address": r"(?:ship to|shipping address|delivery address)\s*[:：-]\s*([^\n]{5,180})",
    }
    for key, pattern in generic_patterns.items():
        if not value_map.get(key):
            put(key, _first_match(pattern, source))

    # Map canonical values into user-defined schema keys while keeping extra
    # discovered values available in the document's Fields tab and exports.
    aliases = {
        "supplier": "supplier_name", "vendor": "supplier_name", "seller": "supplier_name",
        "invoice_no": "invoice_number", "invoice_id": "invoice_number", "total": "total_amount",
        "grand_total": "total_amount", "tax": "tax_amount", "currency_code": "currency",
        "po_number": "purchase_order_number", "account_number": "bank_account",
    }
    fields: dict[str, str] = {}
    slug_to_label = {re.sub(r"[^a-z0-9]+", "_", d["name"].lower()).strip("_"): d["name"] for d in definitions}
    for definition in definitions:
        label = definition["name"]
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        canonical = aliases.get(slug, slug)
        found = value_map.get(canonical, "")
        if not found:
            human_label = re.sub(r"_+", " ", label).strip()
            found = _first_match(rf"(?:^|\n)\s*{re.escape(human_label)}\s*[:：-]\s*([^\n|;]+)", source)
        fields[label] = found
    for key, value in value_map.items():
        target = slug_to_label.get(key, key)
        fields.setdefault(target, value)

    # Parse line items from coordinate-preserved PDF row blocks.
    item_rows = parse_pdf_line_items(layout_blocks or [])
    tables = []
    if item_rows:
        columns = ["item_number", "description", "quantity", "unit", "unit_price", "line_total"]
        tables = [{"name": "Line items", "columns": columns, "rows": item_rows}]

    lower = source.lower()
    if re.search(r"\b(invoice|tax invoice)\b", lower):
        doc_type = "Invoice"
    elif "purchase order" in lower:
        doc_type = "Purchase order"
    elif "receipt" in lower:
        doc_type = "Receipt"
    elif "statement" in lower:
        doc_type = "Statement"
    else:
        doc_type = "Document"

    important = ("invoice_number", "invoice_date", "supplier_name", "bill_to_name", "subtotal", "tax_amount", "total_amount")
    matched = sum(bool(value_map.get(key)) for key in important)
    confidence = min(0.96, 0.48 + matched * 0.065 + (0.12 if item_rows else 0) + (0.05 if layout_blocks else 0))
    result_notes = list(notes)
    if any("not valid" in line.lower() or "fictional" in line.lower() for line in lines):
        result_notes.append("The source labels itself as a fictional/sample document; values are extracted as printed and are not validated payment instructions.")
    return {
        "document_type": doc_type,
        "fields": fields,
        "tables": tables,
        "confidence": confidence if source else 0.1,
        "notes": result_notes,
    }


def _normalise_evidence(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def _ai_value_is_grounded(key: str, value: Any, source_text: str) -> bool:
    candidate = str(value or "").strip()
    if not candidate or len(candidate) > 500:
        return False
    source_norm = _normalise_evidence(source_text)
    candidate_norm = _normalise_evidence(candidate)
    if not candidate_norm or len(candidate_norm) < 3:
        return False
    # Exact normalized substring is safest for identifiers and descriptive values.
    if candidate_norm in source_norm:
        return True
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", candidate) if len(w) > 2]
    if len(words) >= 3:
        hits = sum(1 for word in words if word in source_text.lower())
        return hits / len(words) >= 0.8
    return False


def merge_extractions(local: dict[str, Any], ai: dict[str, Any], source_text: str, requested_fields: list[Any]) -> dict[str, Any]:
    """Keep source/layout matches authoritative; only merge grounded AI discoveries."""
    merged = normalise_extraction(local, requested_fields)
    ai_fields = ai.get("fields") if isinstance(ai.get("fields"), dict) else {}
    definitions = normalise_field_definitions(requested_fields, use_invoice_defaults=True)
    slug_lookup = {re.sub(r"[^a-z0-9]+", "_", d["name"].lower()).strip("_"): d["name"] for d in definitions}
    for key, value in ai_fields.items():
        slug = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
        canonical = {"supplier": "supplier_name", "vendor": "supplier_name", "total": "total_amount", "grand_total": "total_amount", "invoice_no": "invoice_number"}.get(slug, slug)
        # For fields not present in the configured schema, require the field label
        # itself to appear in the source (e.g. "Project / Reference"), otherwise a
        # correct value could be assigned to the wrong field by a small model.
        if canonical not in slug_lookup and _normalise_evidence(canonical) not in _normalise_evidence(source_text):
            continue
        if not _ai_value_is_grounded(str(key), value, source_text):
            continue
        target = slug_lookup.get(canonical, str(key)[:100])
        if not merged["fields"].get(target):
            merged["fields"][target] = str(value)[:2000]
    if not merged.get("tables") and isinstance(ai.get("tables"), list):
        merged["tables"] = ai["tables"][:5]
    local_type = str(merged.get("document_type") or "").lower()
    ai_type = str(ai.get("document_type") or "").strip()
    if local_type in {"document", "unknown document", "document (rule-based draft)"} and ai_type and _ai_value_is_grounded(ai_type, ai_type, source_text):
        merged["document_type"] = ai_type[:120]
    try:
        ai_confidence = float(ai.get("confidence", 0))
    except (TypeError, ValueError):
        ai_confidence = 0
    if ai_confidence > 1:
        ai_confidence /= 100
    merged["confidence"] = max(float(merged.get("confidence", 0)), min(0.88, max(0, ai_confidence)))
    merged["notes"] = list(dict.fromkeys((merged.get("notes") or []) + [str(n)[:300] for n in (ai.get("notes") or [])[:8]]))
    return merged


def process_document(document: Document, db: Session, mailbox: Mailbox | None, setting: AISetting) -> None:
    started = time.perf_counter()
    document.processing_error = ""
    file_path = UPLOAD_DIR / document.stored_name
    extension = Path(document.original_name).suffix.lower()
    try:
        mode = mailbox.engine_mode if mailbox else "auto"
        model_can_see_images = setting.provider == "gemini" or ollama_model_supports_vision(setting.model)
        request_vision = model_can_see_images and mode in {"auto", "vision"}
        text, images, pages, notes = extract_file_content(file_path, extension, include_visual=request_vision)
        layout_blocks = extract_pdf_layout_blocks(file_path, extension)
        stored_fields = json.loads(mailbox.fields_json) if mailbox and mailbox.fields_json else []
        requested_fields = normalise_field_definitions(stored_fields, use_invoice_defaults=True)
        instructions = mailbox.instructions if mailbox else ""
        selected_mode = mode
        if mode == "auto":
            selected_mode = "vision" if images and not text and model_can_see_images else "text"
        elif mode == "vision" and not model_can_see_images:
            selected_mode = "text"
            notes.append(f"The selected model ({setting.model}) is text-only. Local OCR was used instead of visual model input.")
        image_inputs = images if selected_mode == "vision" else []

        # Always make a source-grounded local pass first. For PDFs this also uses
        # text-block coordinates to separate Seller / Bill To / Ship To and rows.
        local_result = heuristic_extraction(text, requested_fields, notes, layout_blocks)
        ai_error = ""
        raw: dict[str, Any] | None = None
        if not text.strip() and not image_inputs:
            ai_error = "No readable text was extracted. Improve OCR or choose a vision-capable model."
        elif setting.provider == "ollama":
            try:
                local_values = local_result.get("fields") if isinstance(local_result.get("fields"), dict) else {}
                missing_field_defs = [d for d in requested_fields if not local_values.get(d["name"])]
                prompt = build_prompt(
                    document.original_name, text, missing_field_defs[:10], instructions, selected_mode,
                    include_tables=not bool(local_result.get("tables")),
                    known_field_names=[key for key, value in local_values.items() if value],
                )
                raw = call_ollama(setting, prompt, [encoded for _, encoded in image_inputs])
            except Exception as exc:
                ai_error = str(exc)
        elif setting.provider == "gemini":
            try:
                local_values = local_result.get("fields") if isinstance(local_result.get("fields"), dict) else {}
                missing_field_defs = [d for d in requested_fields if not local_values.get(d["name"])]
                prompt = build_prompt(
                    document.original_name, text, missing_field_defs[:10], instructions, selected_mode,
                    include_tables=not bool(local_result.get("tables")),
                    known_field_names=[key for key, value in local_values.items() if value],
                )
                raw = call_gemini(setting, prompt, image_inputs)
            except Exception as exc:
                ai_error = str(exc)
        else:
            ai_error = "AI extraction is disabled. Configure Ollama or Gemini in Settings."

        if raw is not None:
            ai_result = normalise_extraction(raw, requested_fields)
            extracted = merge_extractions(local_result, ai_result, text, requested_fields)
            document.engine_used = f"{setting.provider.title()} + source validation"
        else:
            extracted = normalise_extraction(local_result, requested_fields)
            document.engine_used = "PDF layout + local extraction" if layout_blocks else "OCR / text extraction"
            if ai_error:
                extracted["notes"].insert(0, f"AI suggestion unavailable; source-grounded extraction was retained. {ai_error[:350]}")
                document.processing_error = ai_error[:2000]
        extracted["notes"] = list(dict.fromkeys((extracted.get("notes") or []) + notes))
        document.status = "Processed" if float(extracted.get("confidence", 0)) >= 0.72 else "Review"
        if document.status == "Review":
            extracted["notes"].append("Some important values are missing or uncertain. Review the extracted data before export.")
        document.extracted_data = json.dumps(extracted, ensure_ascii=False)
        document.confidence = round(float(extracted.get("confidence", 0)) * 100, 1)
        document.page_count = pages
    except Exception as exc:
        document.status = "Failed"
        document.processing_error = str(exc)[:2000]
        document.engine_used = "File extraction"
        document.extracted_data = json.dumps({"document_type": "Unreadable document", "fields": {}, "tables": [], "confidence": 0, "notes": [str(exc)]}, ensure_ascii=False)
        document.confidence = 0
    finally:
        document.duration_ms = int((time.perf_counter() - started) * 1000)
        document.updated_at = utcnow()
        db.add(document)
        db.commit()


def mailbox_json(mailbox: Mailbox, db: Session) -> dict[str, Any]:
    total = db.scalar(select(func.count()).select_from(Document).where(Document.mailbox_id == mailbox.id)) or 0
    definitions = normalise_field_definitions(json.loads(mailbox.fields_json or "[]"), use_invoice_defaults=False)
    return {
        "id": mailbox.id, "name": mailbox.name, "description": mailbox.description,
        "fields": field_names(definitions), "field_definitions": definitions, "instructions": mailbox.instructions,
        "engine_mode": mailbox.engine_mode, "documents": total, "created_at": mailbox.created_at.isoformat(),
    }


def document_json(document: Document, db: Session) -> dict[str, Any]:
    mailbox = db.get(Mailbox, document.mailbox_id) if document.mailbox_id else None
    try:
        extracted = json.loads(document.extracted_data or "{}")
    except json.JSONDecodeError:
        extracted = {}
    field_definitions = normalise_field_definitions(
        json.loads(mailbox.fields_json or "[]") if mailbox else DEFAULT_INVOICE_FIELD_DEFINITIONS,
        use_invoice_defaults=not bool(mailbox),
    )
    known_slugs = {re.sub(r"[^a-z0-9]+", "_", item["name"].lower()).strip("_") for item in field_definitions}
    for extracted_key in (extracted.get("fields") or {}).keys():
        slug = re.sub(r"[^a-z0-9]+", "_", str(extracted_key).lower()).strip("_")
        if slug and slug not in known_slugs:
            field_definitions.append({"name": str(extracted_key)[:100], "description": "Discovered from the document; verify before export.", "type": "text"})
            known_slugs.add(slug)
    return {
        "id": document.id, "name": document.original_name,
        "mailbox": mailbox.name if mailbox else "Unsorted", "mailbox_id": document.mailbox_id,
        "status": document.status, "confidence": document.confidence,
        "size_bytes": document.size_bytes, "uploaded": document.created_at.isoformat(),
        "updated_at": document.updated_at.isoformat(), "extracted": extracted,
        "engine": document.engine_used, "processing_error": document.processing_error,
        "pages": document.page_count, "duration_ms": document.duration_ms,
        "content_type": document.content_type, "field_definitions": field_definitions,
    }


def document_output_payload(extracted: dict[str, Any], view: str = "object") -> Any:
    """Prepare the document's extracted values as an Object or a List for UI/export."""
    fields = extracted.get("fields") if isinstance(extracted.get("fields"), dict) else {}
    tables = extracted.get("tables") if isinstance(extracted.get("tables"), list) else []
    if view == "list":
        result = [{"field": "document_type", "value": extracted.get("document_type") or "Unknown document"}]
        result.extend({"field": key, "value": value} for key, value in fields.items())
        for table in tables:
            if isinstance(table, dict):
                result.append({"field": table.get("name") or "Line items", "value": table.get("rows") or []})
        return result
    result = {"document_type": extracted.get("document_type") or "Unknown document"}
    result.update(fields)
    for table in tables:
        if isinstance(table, dict):
            result[str(table.get("name") or "line_items").lower().replace(" ", "_")] = table.get("rows") or []
    return result


def owned_document(document_id: str, db: Session, user: User) -> Document:
    document = db.get(Document, document_id)
    if not document or document.user_id != user.id:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    # Migrate additive columns for older Docly prototype databases.
    from sqlalchemy import inspect, text as sql_text
    inspector = inspect(engine)
    time_column_type = "DATETIME" if engine.dialect.name == "sqlite" else "TIMESTAMP WITH TIME ZONE"
    additions = {
        "users": {"last_login_at": time_column_type},
        "mailboxes": {
            "fields_json": "TEXT DEFAULT '[]'", "instructions": "TEXT DEFAULT ''", "engine_mode": "VARCHAR(20) DEFAULT 'auto'",
        },
        "templates": {"instructions": "TEXT DEFAULT ''"},
        "documents": {
            "stored_name": "VARCHAR(255) DEFAULT ''", "updated_at": time_column_type, "engine_used": "VARCHAR(100) DEFAULT 'Text extraction'",
            "processing_error": "TEXT DEFAULT ''", "page_count": "INTEGER DEFAULT 0", "duration_ms": "INTEGER DEFAULT 0",
        },
    }
    with engine.begin() as connection:
        for table, columns in additions.items():
            if table not in inspector.get_table_names():
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for column_name, column_type in columns.items():
                if column_name not in existing:
                    connection.execute(sql_text(f'ALTER TABLE "{table}" ADD COLUMN "{column_name}" {column_type}'))
        # Make old stored file field compatible with the new name.
        if "documents" in inspector.get_table_names():
            cols = {column["name"] for column in inspector.get_columns("documents")}
            if "name" in cols and "stored_name" in cols:
                connection.execute(sql_text("UPDATE documents SET stored_name = name WHERE stored_name IS NULL OR stored_name = ''"))
            if "created_at" in cols and "updated_at" in cols:
                connection.execute(sql_text("UPDATE documents SET updated_at = created_at WHERE updated_at IS NULL"))


def normalise_email(email: str) -> str:
    return str(email).strip().lower()


def otp_code_hash(email: str, code: str) -> str:
    message = f"{email}:{code}".encode("utf-8")
    return hmac.new(JWT_SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def send_otp_email(recipient: str, code: str) -> None:
    """Send a sign-in code using configured SMTP; supports any recipient domain."""
    if not SMTP_HOST or not SMTP_FROM_EMAIL:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL must be configured before email login can be used.")
    if SMTP_USERNAME and not SMTP_PASSWORD:
        raise RuntimeError("SMTP_PASSWORD is required when SMTP_USERNAME is configured.")

    message = EmailMessage()
    message["Subject"] = "Your Docly sign-in code"
    message["From"] = formataddr((SMTP_FROM_NAME, SMTP_FROM_EMAIL))
    message["To"] = recipient
    message.set_content(
        f"Your Docly verification code is: {code}\n\n"
        f"This code expires in {OTP_EXPIRE_MINUTES} minutes and can only be used once.\n"
        "If you did not request this code, you can safely ignore this email."
    )

    context = ssl.create_default_context()
    if SMTP_USE_SSL:
        server_context = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    else:
        server_context = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS)
    with server_context as server:
        if not SMTP_USE_SSL and SMTP_STARTTLS:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        if SMTP_USERNAME:
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.send_message(message)


def user_auth_payload(user: User, is_new_user: bool = False) -> dict[str, Any]:
    return {
        "token": create_token(user.id),
        "user": {"id": user.id, "name": user.name, "email": user.email, "workspace": user.workspace_name, "is_admin": is_admin_user(user)},
        "is_new_user": is_new_user,
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "app": "Docly", "version": "2.2.0", "time": utcnow().isoformat()}


@app.post("/api/auth/otp/request")
def request_email_otp(payload: OTPRequest, request: Request, db: Session = Depends(get_db)):
    email = normalise_email(str(payload.email))
    request_ip = request.client.host if request.client else "unknown"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    one_hour_ago = now - timedelta(hours=1)
    ip_requests = db.scalar(
        select(func.count()).select_from(EmailOTP).where(
            EmailOTP.request_ip == request_ip, EmailOTP.created_at >= one_hour_ago
        )
    ) or 0
    if ip_requests >= OTP_MAX_PER_IP_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many sign-in code requests from this network. Please try again later.")
    recent = db.scalars(
        select(EmailOTP).where(EmailOTP.email == email, EmailOTP.created_at >= one_hour_ago)
        .order_by(EmailOTP.created_at.desc())
    ).all()
    if len(recent) >= OTP_MAX_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many codes requested for this email. Please try again later.")
    if recent and (now - recent[0].created_at).total_seconds() < OTP_RESEND_SECONDS:
        remaining = OTP_RESEND_SECONDS - int((now - recent[0].created_at).total_seconds())
        raise HTTPException(status_code=429, detail=f"Please wait {max(1, remaining)} seconds before requesting another code.")

    # A new code invalidates all previous unused codes for this email.
    old_codes = db.scalars(select(EmailOTP).where(EmailOTP.email == email, EmailOTP.consumed_at.is_(None))).all()
    for old in old_codes:
        old.consumed_at = now

    code = f"{secrets.randbelow(1_000_000):06d}"
    otp = EmailOTP(
        id=str(uuid.uuid4()), email=email, request_ip=request_ip, code_hash=otp_code_hash(email, code),
        created_at=now, expires_at=now + timedelta(minutes=OTP_EXPIRE_MINUTES), attempts=0,
    )
    db.add(otp)
    db.commit()
    try:
        send_otp_email(email, code)
    except Exception as exc:
        logger.exception("Could not send Docly sign-in code")
        db.delete(otp)
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="Could not send the verification email. Configure SMTP_HOST, SMTP_FROM_EMAIL and your SMTP credentials in .env, then restart Docly.",
        ) from exc

    return {
        "ok": True,
        "message": f"A verification code has been sent to {email}.",
        "expires_in_seconds": OTP_EXPIRE_MINUTES * 60,
        "resend_after_seconds": OTP_RESEND_SECONDS,
    }


@app.post("/api/auth/otp/verify")
def verify_email_otp(payload: OTPVerifyRequest, db: Session = Depends(get_db)):
    email = normalise_email(str(payload.email))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    otp = db.scalar(
        select(EmailOTP).where(EmailOTP.email == email, EmailOTP.consumed_at.is_(None))
        .order_by(EmailOTP.created_at.desc()).with_for_update()
    )
    if not otp:
        raise HTTPException(status_code=400, detail="No active verification code was found. Request a new code.")
    if otp.expires_at <= now:
        otp.consumed_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="That verification code has expired. Request a new one.")
    if otp.attempts >= OTP_MAX_ATTEMPTS:
        otp.consumed_at = now
        db.commit()
        raise HTTPException(status_code=429, detail="Too many incorrect attempts. Request a new code.")

    expected_hash = otp_code_hash(email, payload.code)
    if not hmac.compare_digest(otp.code_hash, expected_hash):
        otp.attempts += 1
        if otp.attempts >= OTP_MAX_ATTEMPTS:
            otp.consumed_at = now
        db.commit()
        remaining = max(0, OTP_MAX_ATTEMPTS - otp.attempts)
        message = "Incorrect verification code. Request a new code." if remaining == 0 else f"Incorrect verification code. {remaining} attempt(s) remaining."
        raise HTTPException(status_code=400, detail=message)

    otp.consumed_at = now
    user = db.scalar(select(User).where(User.email == email))
    is_new_user = user is None
    if user is None:
        local_part = email.split("@", 1)[0]
        cleaned_name = re.sub(r"[._+\-]+", " ", local_part).strip()
        name = (cleaned_name.title() or "Docly user")[:120]
        user = User(
            id=str(uuid.uuid4()), name=name, email=email,
            password_hash=password_hash(secrets.token_urlsafe(32)), workspace_name="My workspace",
            last_login_at=now.replace(tzinfo=timezone.utc),
        )
        db.add(user)
    else:
        user.last_login_at = now.replace(tzinfo=timezone.utc)
    db.commit()
    create_workspace_defaults(db, user)
    return user_auth_payload(user, is_new_user=is_new_user)


# Password-based routes are deliberately disabled so they cannot bypass email OTP.
@app.post("/api/auth/register")
def legacy_register_disabled():
    raise HTTPException(status_code=410, detail="Password registration is disabled. Use email verification instead.")


@app.post("/api/auth/login")
def legacy_login_disabled():
    raise HTTPException(status_code=410, detail="Password login is disabled. Request and verify an email code instead.")


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "name": user.name, "email": user.email, "workspace": user.workspace_name, "is_admin": is_admin_user(user)}


@app.get("/api/admin/users")
def admin_list_users(db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> dict[str, Any]:
    """List registered accounts for configured administrators only."""
    users = db.scalars(select(User).order_by(User.created_at.desc())).all()
    result = []
    for account in users:
        document_count = db.scalar(
            select(func.count()).select_from(Document).where(Document.user_id == account.id)
        ) or 0
        mailbox_count = db.scalar(
            select(func.count()).select_from(Mailbox).where(Mailbox.user_id == account.id)
        ) or 0
        result.append({
            "id": account.id,
            "name": account.name,
            "email": account.email,
            "workspace": account.workspace_name,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "last_login_at": account.last_login_at.isoformat() if account.last_login_at else None,
            "documents": document_count,
            "mailboxes": mailbox_count,
            "is_admin": is_admin_user(account),
        })
    return {"users": result, "total": len(result)}


@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db), user: User = Depends(current_user)):
    base = select(Document).where(Document.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(Document).where(Document.user_id == user.id)) or 0
    processed = db.scalar(select(func.count()).select_from(Document).where(Document.user_id == user.id, Document.status == "Processed")) or 0
    review = db.scalar(select(func.count()).select_from(Document).where(Document.user_id == user.id, Document.status == "Review")) or 0
    failed = db.scalar(select(func.count()).select_from(Document).where(Document.user_id == user.id, Document.status == "Failed")) or 0
    recent = db.scalars(base.order_by(Document.created_at.desc()).limit(6)).all()
    mailboxes = db.scalars(select(Mailbox).where(Mailbox.user_id == user.id)).all()
    avg_ms = db.scalar(select(func.avg(Document.duration_ms)).where(Document.user_id == user.id, Document.duration_ms > 0)) or 0
    week_start = (utcnow() - timedelta(days=6)).date()
    recent_dates = db.scalars(select(Document.created_at).where(Document.user_id == user.id, Document.created_at >= datetime.combine(week_start, datetime.min.time(), tzinfo=timezone.utc))).all()
    counts: dict[str, int] = {}
    for created_at in recent_dates:
        counts[created_at.date().isoformat()] = counts.get(created_at.date().isoformat(), 0) + 1
    volume = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        volume.append({"date": day.isoformat(), "label": day.strftime("%a"), "count": counts.get(day.isoformat(), 0)})
    return {
        "stats": {"total": total, "processed": processed, "review": review, "failed": failed, "processing_time": round(avg_ms / 1000, 1)},
        "recent": [document_json(d, db) for d in recent],
        "mailboxes": len(mailboxes),
        "success_rate": round((processed / total) * 100, 1) if total else 0,
        "volume": volume,
    }


@app.get("/api/mailboxes")
def list_mailboxes(db: Session = Depends(get_db), user: User = Depends(current_user)):
    items = db.scalars(select(Mailbox).where(Mailbox.user_id == user.id).order_by(Mailbox.created_at)).all()
    return [mailbox_json(m, db) for m in items]


@app.post("/api/mailboxes", status_code=201)
def create_mailbox(payload: MailboxRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    mode = payload.engine_mode if payload.engine_mode in {"auto", "text", "vision"} else "auto"
    definitions = normalise_field_definitions(payload.fields, use_invoice_defaults=not bool(payload.fields))
    mailbox = Mailbox(id=str(uuid.uuid4()), user_id=user.id, name=payload.name.strip(), description=payload.description.strip(), fields_json=json.dumps(definitions), instructions=payload.instructions.strip(), engine_mode=mode)
    db.add(mailbox)
    db.commit()
    return mailbox_json(mailbox, db)


@app.patch("/api/mailboxes/{mailbox_id}")
def update_mailbox(mailbox_id: str, payload: MailboxRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    mailbox = db.get(Mailbox, mailbox_id)
    if not mailbox or mailbox.user_id != user.id:
        raise HTTPException(status_code=404, detail="Mailbox not found")
    mailbox.name = payload.name.strip()
    mailbox.description = payload.description.strip()
    mailbox.fields_json = json.dumps(normalise_field_definitions(payload.fields, use_invoice_defaults=False))
    mailbox.instructions = payload.instructions.strip()
    mailbox.engine_mode = payload.engine_mode if payload.engine_mode in {"auto", "text", "vision"} else "auto"
    db.commit()
    return mailbox_json(mailbox, db)


@app.delete("/api/mailboxes/{mailbox_id}", status_code=204)
def delete_mailbox(mailbox_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    mailbox = db.get(Mailbox, mailbox_id)
    if not mailbox or mailbox.user_id != user.id:
        raise HTTPException(status_code=404, detail="Mailbox not found")
    for document in db.scalars(select(Document).where(Document.mailbox_id == mailbox.id)).all():
        document.mailbox_id = None
    db.delete(mailbox)
    db.commit()
    return None


@app.get("/api/templates")
def list_templates(db: Session = Depends(get_db), user: User = Depends(current_user)):
    templates = db.scalars(select(Template).where(Template.user_id == user.id).order_by(Template.created_at)).all()
    return [{"id": t.id, "name": t.name, "description": t.description, "fields": field_names(normalise_field_definitions(json.loads(t.fields_json or "[]"))), "field_definitions": normalise_field_definitions(json.loads(t.fields_json or "[]")), "instructions": t.instructions} for t in templates]


@app.post("/api/templates", status_code=201)
def create_template(payload: TemplateRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    definitions = normalise_field_definitions(payload.fields, use_invoice_defaults=not bool(payload.fields))
    template = Template(id=str(uuid.uuid4()), user_id=user.id, name=payload.name.strip(), description=payload.description.strip(), fields_json=json.dumps(definitions), instructions=payload.instructions.strip())
    db.add(template)
    db.commit()
    return {"id": template.id, "name": template.name, "description": template.description, "fields": field_names(definitions), "field_definitions": definitions, "instructions": template.instructions}


@app.delete("/api/templates/{template_id}", status_code=204)
def delete_template(template_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    template = db.get(Template, template_id)
    if not template or template.user_id != user.id:
        raise HTTPException(status_code=404, detail="Template not found")
    db.delete(template)
    db.commit()
    return None


@app.get("/api/workflows")
def list_workflows(db: Session = Depends(get_db), user: User = Depends(current_user)):
    items = db.scalars(select(Workflow).where(Workflow.user_id == user.id).order_by(Workflow.created_at)).all()
    return [{"id": w.id, "name": w.name, "description": w.description, "enabled": w.enabled} for w in items]


@app.post("/api/workflows", status_code=201)
def create_workflow(payload: WorkflowRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    workflow = Workflow(id=str(uuid.uuid4()), user_id=user.id, name=payload.name.strip(), description=payload.description.strip(), enabled=payload.enabled)
    db.add(workflow)
    db.commit()
    return {"id": workflow.id, "name": workflow.name, "description": workflow.description, "enabled": workflow.enabled}


@app.patch("/api/workflows/{workflow_id}")
def toggle_workflow(workflow_id: str, payload: WorkflowToggleRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    workflow = db.get(Workflow, workflow_id)
    if not workflow or workflow.user_id != user.id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    workflow.enabled = payload.enabled
    db.commit()
    return {"id": workflow.id, "name": workflow.name, "description": workflow.description, "enabled": workflow.enabled}


@app.get("/api/documents")
def list_documents(q: str = "", status: str = "", mailbox_id: str = "", db: Session = Depends(get_db), user: User = Depends(current_user)):
    statement = select(Document).where(Document.user_id == user.id)
    if q:
        statement = statement.where(Document.original_name.ilike(f"%{q[:150]}%"))
    if status and status in {"Processed", "Review", "Failed"}:
        statement = statement.where(Document.status == status)
    if mailbox_id:
        statement = statement.where(Document.mailbox_id == mailbox_id)
    documents = db.scalars(statement.order_by(Document.created_at.desc()).limit(500)).all()
    return [document_json(d, db) for d in documents]


@app.post("/api/documents/upload", status_code=201)
async def upload_documents(
    files: list[UploadFile] = File(...),
    mailbox_id: str = Form(default=""),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    mailbox = None
    if mailbox_id:
        mailbox = db.get(Mailbox, mailbox_id)
        if not mailbox or mailbox.user_id != user.id:
            raise HTTPException(status_code=404, detail="Mailbox not found")
    setting = default_ai_settings(db, user)
    if len(files) > 25:
        raise HTTPException(status_code=413, detail="Upload up to 25 files per batch.")
    created: list[dict[str, Any]] = []
    for upload in files:
        original_name = Path(upload.filename or "document").name
        extension = Path(original_name).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=415, detail=f"Unsupported file type: {extension or 'no extension'}. Supported: PDF, images, DOCX, XLSX, CSV, TXT, EML, HTML and PPTX.")
        data = await upload.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"{original_name} exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.")
        if not data:
            raise HTTPException(status_code=400, detail=f"{original_name} is empty.")
        stored_name = f"{uuid.uuid4().hex}{extension}"
        target = UPLOAD_DIR / stored_name
        target.write_bytes(data)
        document = Document(
            id=str(uuid.uuid4()), user_id=user.id, mailbox_id=mailbox.id if mailbox else None,
            name=stored_name, stored_name=stored_name, original_name=original_name[:255],
            content_type=upload.content_type or "application/octet-stream", size_bytes=len(data),
            status="Processing", confidence=0, extracted_data="{}",
        )
        db.add(document)
        db.commit()
        process_document(document, db, mailbox, setting)
        created.append(document_json(document, db))
    return created


@app.get("/api/documents/{document_id}")
def get_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return document_json(owned_document(document_id, db, user), db)


@app.patch("/api/documents/{document_id}")
def update_document(document_id: str, payload: DocumentUpdateRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    document = owned_document(document_id, db, user)
    if payload.status not in {"Processed", "Review"}:
        raise HTTPException(status_code=422, detail="Status must be Processed or Review")
    try:
        extracted = normalise_extraction(payload.extracted)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid extraction data: {exc}")
    document.extracted_data = json.dumps(extracted, ensure_ascii=False)
    document.confidence = round(extracted["confidence"] * 100, 1)
    document.status = payload.status
    document.processing_error = ""
    document.updated_at = utcnow()
    db.commit()
    return document_json(document, db)


@app.post("/api/documents/{document_id}/reprocess")
def reprocess_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    document = owned_document(document_id, db, user)
    mailbox = db.get(Mailbox, document.mailbox_id) if document.mailbox_id else None
    setting = default_ai_settings(db, user)
    document.status = "Processing"
    db.commit()
    process_document(document, db, mailbox, setting)
    return document_json(document, db)


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    document = owned_document(document_id, db, user)
    path = UPLOAD_DIR / document.stored_name
    db.delete(document)
    db.commit()
    if path.exists():
        path.unlink(missing_ok=True)
    return None


@app.get("/api/documents/{document_id}/download")
def download_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    document = owned_document(document_id, db, user)
    path = UPLOAD_DIR / document.stored_name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Stored file not found")
    return FileResponse(path, filename=document.original_name, media_type=document.content_type)


@app.get("/api/documents/{document_id}/export")
def export_one_document(
    document_id: str,
    format: str = Query(default="json", pattern="^(csv|json|xlsx)$"),
    view: str = Query(default="object", pattern="^(object|list)$"),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    document = owned_document(document_id, db, user)
    try:
        extracted = json.loads(document.extracted_data or "{}")
    except json.JSONDecodeError:
        extracted = {}
    output = document_output_payload(extracted, view)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(document.original_name).stem)[:80] or "document"
    if format == "json":
        return JSONResponse(output, headers={"Content-Disposition": f'attachment; filename="{safe_stem}-{view}.json"'})

    flat = {
        "file_name": document.original_name,
        "mailbox": db.get(Mailbox, document.mailbox_id).name if document.mailbox_id and db.get(Mailbox, document.mailbox_id) else "Unsorted",
        "status": document.status,
        "confidence": document.confidence,
    }
    object_data = document_output_payload(extracted, "object")
    for key, value in object_data.items():
        flat[key] = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value

    if format == "csv":
        output_buffer = io.StringIO()
        writer = csv.DictWriter(output_buffer, fieldnames=list(flat.keys()), extrasaction="ignore")
        writer.writeheader()
        writer.writerow(flat)
        return Response(
            output_buffer.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}.csv"'},
        )

    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Extracted data"
    sheet.append(["Field", "Value"])
    for key, value in flat.items():
        sheet.append([key, value])
    line_items = next((table for table in (extracted.get("tables") or []) if isinstance(table, dict)), None)
    if line_items:
        line_sheet = workbook.create_sheet("Line items")
        columns = line_items.get("columns") or []
        line_sheet.append(columns)
        for row in line_items.get("rows") or []:
            line_sheet.append([row.get(column, "") for column in columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_stem}.xlsx"'},
    )


@app.get("/api/export")
def export_documents(format: str = Query(default="csv", pattern="^(csv|json|xlsx)$"), view: str = Query(default="object", pattern="^(object|list)$"), db: Session = Depends(get_db), user: User = Depends(current_user)):
    documents = db.scalars(select(Document).where(Document.user_id == user.id).order_by(Document.created_at.desc())).all()
    rows = [document_json(d, db) for d in documents]
    if format == "json":
        if view == "list":
            payload = [{"file_name": row["name"], "data": document_output_payload(row.get("extracted") or {}, "list")} for row in rows]
        else:
            payload = {row["name"]: document_output_payload(row.get("extracted") or {}, "object") for row in rows}
        return JSONResponse(payload, headers={"Content-Disposition": f"attachment; filename=docly-export-{view}.json"})
    field_names = ["name", "mailbox", "status", "confidence", "uploaded", "engine", "document_type"]
    dynamic_fields: list[str] = []
    for row in rows:
        for key in (row.get("extracted") or {}).get("fields", {}):
            if key not in dynamic_fields:
                dynamic_fields.append(key)
    field_names += dynamic_fields
    if format == "csv":
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=field_names, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            extracted = row.get("extracted") or {}
            flattened = {key: row.get(key, "") for key in ["name", "mailbox", "status", "confidence", "uploaded", "engine"]}
            flattened["document_type"] = extracted.get("document_type", "")
            flattened.update(extracted.get("fields", {}))
            writer.writerow(flattened)
        return JSONResponse({"filename": "docly-export.csv", "content": output.getvalue()})
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Extracted data"
    sheet.append(field_names)
    for row in rows:
        extracted = row.get("extracted") or {}
        flattened = {key: row.get(key, "") for key in ["name", "mailbox", "status", "confidence", "uploaded", "engine"]}
        flattened["document_type"] = extracted.get("document_type", "")
        flattened.update(extracted.get("fields", {}))
        sheet.append([flattened.get(key, "") for key in field_names])
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 40)
    buffer = io.BytesIO()
    workbook.save(buffer)
    from fastapi.responses import Response
    return Response(buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=docly-export.xlsx"})


@app.get("/api/settings/ai")
def read_ai_settings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    setting = default_ai_settings(db, user)
    return {
        "provider": setting.provider, "model": setting.model, "base_url": setting.base_url,
        "key_configured": bool(setting.api_key_encrypted),
        "gemini_key_configured": bool(setting.api_key_encrypted) if setting.provider == "gemini" else False,
    }


@app.put("/api/settings/ai")
def save_ai_settings(payload: AISettingRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if payload.provider not in {"ollama", "gemini", "none"}:
        raise HTTPException(status_code=422, detail="Provider must be ollama, gemini or none")
    setting = default_ai_settings(db, user)
    setting.provider = payload.provider
    setting.model = payload.model.strip()
    setting.base_url = payload.base_url.strip().rstrip("/") or "http://localhost:11434"
    if payload.api_key is not None and payload.api_key.strip():
        setting.api_key_encrypted = encrypt_secret(payload.api_key.strip())
    db.commit()
    return read_ai_settings(db, user)


@app.post("/api/settings/ai/test")
def test_ai_settings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    setting = default_ai_settings(db, user)
    if setting.provider == "none":
        raise HTTPException(status_code=400, detail="Select Ollama or Gemini before testing the connection.")
    if setting.provider == "ollama":
        base = setting.base_url.rstrip("/")
        try:
            response = httpx.get(f"{base}/api/tags", timeout=httpx.Timeout(12, connect=5))
            response.raise_for_status()
            models = response.json().get("models", [])
            names = [m.get("name", "") for m in models]
            matched = any(name == setting.model or name.startswith(setting.model + ":") for name in names)
            return {"ok": True, "provider": "ollama", "model": setting.model, "model_available": matched, "available_models": names, "message": "Ollama is reachable." if matched else "Ollama is reachable, but this model is not installed. Pull it first."}
        except httpx.ConnectError:
            raise HTTPException(status_code=502, detail=f"Could not reach Ollama at {base}. Start Ollama and check the Base URL.")
        except httpx.HTTPStatusError as exc:
            raise HTTPException(status_code=502, detail=f"Ollama returned HTTP {exc.response.status_code}.")
    api_key = decrypt_secret(setting.api_key_encrypted)
    if not api_key:
        raise HTTPException(status_code=400, detail="Add a Gemini API key before testing the connection.")
    try:
        response = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json", "Api-Revision": "2026-05-20"},
            json={"model": setting.model, "input": "Reply with the single word OK."},
            timeout=httpx.Timeout(45, connect=10),
        )
        response.raise_for_status()
        return {"ok": True, "provider": "gemini", "model": setting.model, "message": "Gemini API connection succeeded."}
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("error", {}).get("message", exc.response.text[:500])
        except Exception:
            detail = exc.response.text[:500]
        raise HTTPException(status_code=502, detail=f"Gemini API returned an error: {detail}")
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Gemini connection test timed out.")


@app.get("/api/settings/ai/models")
def ollama_models(db: Session = Depends(get_db), user: User = Depends(current_user)):
    setting = default_ai_settings(db, user)
    if setting.provider != "ollama":
        return {"models": []}
    try:
        response = httpx.get(f"{setting.base_url.rstrip('/')}/api/tags", timeout=httpx.Timeout(10, connect=5))
        response.raise_for_status()
        return {"models": [m.get("name", "") for m in response.json().get("models", [])]}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not list Ollama models: {exc}")


@app.get("/api/export/README")
def export_help():
    return {"formats": ["csv", "json", "xlsx"], "note": "Only documents owned by the authenticated account are included."}


# Frontend is served by FastAPI from this directory.
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")
