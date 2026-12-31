# Docly — document parsing workspace

Docly is a self-hostable, Parseur-inspired document intake and extraction app. It includes a browser UI, FastAPI backend, user accounts, per-mailbox extraction schemas, OCR/text extraction, local Ollama and hosted Gemini model adapters, a human-review step, and CSV/JSON/XLSX export.

> This is an independent implementation inspired by common document-parsing workflows. It is not affiliated with or a copy of Parseur. Email inbox receiving, cloud storage connectors, enterprise user roles, and production workflow execution are not included.

## What is implemented

- Passwordless email sign-in using a six-digit OTP, with expiring one-time codes, resend cooldown, per-email hourly rate limits and attempt limits. A new workspace is created only after the email code is verified. There is no recipient-domain allowlist; any valid email domain is accepted, subject to your SMTP provider's delivery rules.
- JWT sessions; each account's data is scoped to that user. Password-based login and registration endpoints are disabled so they cannot bypass OTP verification.
- Mailboxes with custom field schemas, extraction instructions, and `auto`, `text`, or `vision` processing modes.
- Field schemas with a machine-readable key, description and data type (`text`, `date`, `number`, `currency`, `email`, `phone` or `boolean`). Add, edit, remove and reorder fields in the mailbox editor. New mailboxes start with a broad invoice schema that can be customised.
- Upload up to 25 files in one batch (20 MB per file by default): PDF, PNG/JPEG/WEBP/TIFF/BMP, DOCX, XLSX, CSV, TXT, Markdown, EML, HTML, XML, PPTX, and RTF.
- File text extraction for supported formats. PDF pages and images are OCR'd with Tesseract when available. In the Docker image, English Tesseract OCR is installed.
- Structured AI extraction through **Ollama** (local) or **Gemini API**. Extracted output has document type, key/value fields, line-item tables, confidence, and processing notes.
- Hybrid invoice extraction: Docly first reads selectable PDF text and text-block coordinates to capture labelled fields, party/address columns, totals and item rows. The compact LLM pass suggests additional values only; source-grounded local values take precedence. When AI is unavailable, confidence-qualified local results can still be marked **Processed**, while uncertain results remain **Review**.
- Document detail/review with Object or List output views, editable/addable/removable output values, copy-as-JSON, single-document Excel/CSV/JSON downloads, delete and reprocess actions.
- Templates and workflow records, and workspace export to CSV, JSON or XLSX. Excel document exports include a separate line-items worksheet when extracted table rows exist.
- SQLite database stored in the project folder at `data/docly.db` for both local and Docker runs. No database server is needed for normal operation. The optional `legacy-migration` Compose profile can import an older PostgreSQL database once.

## Windows quick start — no Docker required (recommended)

If you want the database as a normal file in this project folder and do not want to run Docker commands, use the Windows launcher:

1. Install Python 3.11 or newer.
2. Copy `.env.example` to `.env` if the launcher has not created it yet.
3. In `.env`, set `JWT_SECRET` to a long random value, set `ADMIN_EMAILS` to the email address you will use to sign in, configure SMTP once, and set `OLLAMA_BASE_URL=http://localhost:11434` for Ollama installed on Windows.
4. Double-click `run-docly.bat`. On first launch it creates `.venv` and installs the Python requirements; later launches reuse them.
5. Open `http://127.0.0.1:8000`.

Docly creates and updates the SQLite file at `data\docly.db` inside this project. To see registered users in Docly, sign in with the address listed in `ADMIN_EMAILS`, click your profile at the bottom-left, and choose **Manage users**. To inspect the raw database without Docker or SQL commands, install [DB Browser for SQLite](https://sqlitebrowser.org/), open `data\docly.db`, and select the `users` table.

**Login design:** the current login is intentionally passwordless email OTP, as requested earlier. The user enters an email address, receives a one-time code, and enters the code. There is no username/password field or user password to look up in the database. The `users.name` display value is initially derived from the part of the email before `@`; `password_hash` is only a compatibility placeholder and is not used to authenticate.

Do not run the local Windows launcher and the Docker web container against the same SQLite file at the same time.

## Quick start — local project database

Docly now uses a normal SQLite file stored at `data/docly.db` inside this project. When you run the app in Docker, Compose mounts `./data` directly into the container, so the database remains visible and backed up with the project files. PostgreSQL is not started during normal use.

1. Install Docker Desktop, or use the no-Docker Windows launcher described below.
2. Copy `.env.example` to `.env`.
3. Set a long random `JWT_SECRET` and set `ADMIN_EMAILS` to the email address you use to sign in. Separate multiple administrators with commas.
4. Configure SMTP as described in **Email OTP sign-in** below.
5. Start Docly:

   ```powershell
   docker compose up --build -d
   ```

6. Open [http://localhost:8000](http://localhost:8000). Sign in with your email OTP. The database file appears at `data/docly.db`.
7. Click your profile menu → **Manage users** (or **Users** in the sidebar) to see registered accounts, registration time, last verified sign-in, role, and document count. You do not need Docker or SQL commands to view users.

### Use Docly without Docker on Windows

1. Install Python 3.11 or newer.
2. Double-click `run-docly.bat`. On first run it creates `.venv`, installs requirements and starts Docly.
3. Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

This uses exactly the same `data/docly.db` file as Docker Compose. Do not run the Windows launcher and Docker web container at the same time against the same SQLite file.

### Move existing accounts and documents from the old PostgreSQL setup

If you have already registered users or uploaded documents in the older PostgreSQL-based Docly, migrate them before switching fully to SQLite. This is a one-time operation; afterwards you do not need PostgreSQL for normal use.

1. Keep your existing `.env` and its `POSTGRES_PASSWORD`. Keep the old PostgreSQL Docker volume; do not run `docker compose down -v`.
2. Copy the updated files into your existing project folder, including `migrate_postgres_to_sqlite.py` and the new `docker-compose.yml`.
3. Run the one-time import:

   ```powershell
   docker compose --profile legacy-migration run --rm migrate
   ```

   It copies Docly tables into `data/docly.db`, retaining IDs and relationships. Existing rows in the target file with the same primary key are skipped, so you can safely rerun the migration if needed.
4. Set `ADMIN_EMAILS` in `.env` to your verified Docly login email.
5. Start normal Docly (SQLite only):

   ```powershell
   docker compose up -d --build web
   ```

6. Once you have confirmed your users and documents are present, you may stop the legacy database container:

   ```powershell
   docker compose --profile legacy-migration stop postgres
   ```

   Keep the old PostgreSQL volume until you have backed up and verified `data/docly.db`.

The optional `postgres` and `migrate` services only run when the `legacy-migration` profile is explicitly selected. A normal `docker compose up` starts only the Docly web app with SQLite.

### Configure fields and output formats

- Open **Mailboxes** and click the menu on a mailbox to edit its schema.
- Each field has a key, description and type. You can add, edit, remove and move fields up/down. **Load invoice fields** replaces the current list with Docly's standard invoice field set (35 fields).
- Saving a mailbox schema changes the fields used for future uploads and when you reprocess documents in that mailbox. Existing extracted values are not overwritten until you reprocess.
- Open a document and select **Data** to preview the extracted result as an **Object** or **List**. Select **Fields** to edit extracted values or add/remove a value on that document.
- **Options & Download** exports that document as Excel, CSV or JSON, copies the selected Object/List view as JSON, or opens Workflows. Excel exports have a separate Line items worksheet when table rows were detected.
- To update a reusable schema, edit the mailbox. Adding a value on a document's Fields tab changes that document only; it does not modify the mailbox schema.

SQLite schema updates are applied automatically on startup. The normal Compose configuration passes Ollama, SMTP/OTP, admin email and database settings from `.env` into the web container. Existing PostgreSQL records should be imported with the one-time migration steps above before switching to the SQLite runtime.

### Use Ollama from Docker

Install Ollama on the host machine, then pull a model. For example:

```bash
ollama pull qwen2.5:1.5b
```

**Recommended for a CPU-only PC with 16 GB RAM:** start with `qwen2.5:1.5b`. Docly uses a 4K context, a 512-token compact JSON response budget, a 5,000-character source-text cap, repetition controls, one short retry (12-second timeout), and a 30-second primary request timeout. It keeps the model loaded for 5 minutes. The prompt asks for only populated fields, not a 35-key object full of blanks. For PDF invoices, local layout extraction captures reliable labelled values and item rows first; the LLM is asked to identify additional relevant fields and any local/model mismatch is resolved in favour of source-grounded values. These are starting settings, not a guaranteed processing-time promise.

If `qwen2.5:1.5b` repeatedly produces poor results, try `qwen2.5:3b` for a stability/quality trade-off. It is larger and may be slower on a CPU-only PC. For direct visual understanding of scanned pages, use a separate vision-capable model only when needed; vision models are more demanding on a CPU-only computer. Prefer Auto/Text mode so Tesseract OCR can provide text to the smaller text model.

### Invoice extraction accuracy and speed

- PDFs with selectable text are parsed using their text blocks and coordinates. This separates Seller, Bill To and Ship To regions and retains item-row grouping rather than flattening all columns into one prompt.
- The local pass captures clearly labelled invoice IDs/dates, party details, references, currency, subtotal, discounts, taxable amount, tax and total, payment details, and visible line items.
- Ollama receives a compact prompt with only missing field hints and the original text. It may suggest additional fields, but values already grounded in PDF text/layout are not overwritten by model guesses. New AI-discovered fields are accepted only when their labels and values are supported by the source.
- Scanned images/PDFs still depend on Tesseract OCR. OCR quality, language packs, skew and image resolution can affect results. Use a vision model only when the document has no usable text/OCR; vision models are slower on CPU-only hardware.
- The uploaded `us_sample_invoice.pdf` is a synthetic test fixture included with the test suite. It is explicitly marked fictional and its routing number/account details are placeholders, not valid payment instructions.

Open **Settings → AI extraction provider**, select Ollama, keep the Docker URL `http://host.docker.internal:11434`, enter the model name exactly as Ollama lists it, save, then choose **Test connection**. The Compose file maps `host.docker.internal` to the host gateway. On some Linux installations, Ollama must be configured to listen beyond `127.0.0.1` for the container to reach it; restrict network access appropriately.

For a non-Docker local run, use `http://localhost:11434` as the Ollama base URL.

## Use Gemini

1. Create a Gemini API key in Google AI Studio.
2. In Docly, open **Settings → AI extraction provider** and choose Google Gemini API.
3. Enter the current model ID (the UI starts with `gemini-3.8-flash`), paste your API key, save, and test the connection.

Gemini uses Google's Interactions API and structured JSON output. Model availability, free-tier quota, data handling and pricing can vary by account, model and region. Do not assume unlimited free usage; confirm the current terms in your Google AI Studio account.

## Email OTP sign-in (required)

Docly now signs users in only after they verify a six-digit code sent to their email address. There is no hard-coded domain allowlist: Gmail, Outlook, company domains and other valid email domains can be used. The **sender** must still be configured with an SMTP service that is allowed to send mail; the recipient's email domain does not need to match the sender's domain.

For Gmail SMTP, enable two-step verification on the sender Google account and create an App Password. Do not put your normal Gmail password in this file. Then set these values in `.env`:

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=your-sender@gmail.com
SMTP_PASSWORD=your-16-character-app-password
SMTP_FROM_EMAIL=your-sender@gmail.com
SMTP_FROM_NAME=Docly
SMTP_USE_SSL=false
SMTP_STARTTLS=true
```

For another mail service, use the SMTP host, port, username, password, and sender address supplied by that provider. Standard STARTTLS commonly uses port 587; implicit SSL commonly uses port 465 (set `SMTP_USE_SSL=true` and `SMTP_STARTTLS=false` for port 465).

The OTP expires after 10 minutes by default, can be requested once per 60 seconds per address, and is limited to five requests per address per hour and 30 per source IP per hour. Each code allows five verification attempts. Tune `OTP_EXPIRE_MINUTES`, `OTP_RESEND_SECONDS`, `OTP_MAX_PER_HOUR`, `OTP_MAX_PER_IP_PER_HOUR` and `OTP_MAX_ATTEMPTS` in `.env` if needed. OTP hashes—not plaintext codes—are stored in the database. The code is never returned by the API.

After editing `.env`, recreate the web container so Compose passes the SMTP variables into it:

```powershell
docker compose up -d --build --force-recreate web
```

If the SMTP settings are missing or incorrect, the login form displays a configuration/delivery error and does not grant access. The request and verify endpoints are `POST /api/auth/otp/request` and `POST /api/auth/otp/verify`. The old password routes return HTTP 410 and cannot issue a session.

## Local run without Docker

Python 3.11+ is recommended. Tesseract OCR is optional but recommended for scans (install Tesseract separately; add language packs as required).

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux:
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

For local Ollama, edit `.env` and set:

```env
OLLAMA_BASE_URL=http://localhost:11434
```

The app defaults to a local SQLite database at `data/docly.db`; no separate database server is needed. The same folder is used by the Docker bind mount. On Windows, you can also double-click `run-docly.bat` to create a virtual environment, install dependencies on first use, and launch Docly without Docker. Start it manually with:

```bash
uvicorn main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

To view registered users, set `ADMIN_EMAILS` to your sign-in email in `.env`, then open **Manage users** from the profile menu. The `/api/admin/users` endpoint is protected and only returns data to configured administrators.

## Local database and user administration

- Database file: `data/docly.db` (SQLite). It is stored beside `main.py` in the project folder and persists across app/container rebuilds.
- Users and verified login timestamps are stored in the `users` table. OTP hashes and expiry/attempt metadata are stored in `email_otps`.
- Browser login tokens remain in browser Local Storage (`docly_token`); they are not stored as plaintext credentials in SQLite.
- Uploaded files remain under `uploads/`.
- Set `ADMIN_EMAILS` to your email address to reveal the **Users** page. Only admins configured there can list all accounts.
- The Users page shows email, display name, admin/member status, registration date, last successful OTP sign-in, and document count.
- Back up the whole `data/` folder and `uploads/` folder. Do not place the live SQLite database on a network share that does not support SQLite file locking.

## API

- Email OTP request: `POST /api/auth/otp/request` with `{ "email": "person@any-domain.example" }`
- Email OTP verify: `POST /api/auth/otp/verify` with `{ "email": "person@any-domain.example", "code": "123456" }`; returns a JWT only after verification.
- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- OpenAPI schema: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)
- Health check: `GET /api/health`
- Upload: `POST /api/documents/upload` (`files` multipart field, optional `mailbox_id`, bearer JWT)
- Documents: `GET /api/documents`, `GET /api/documents/{id}`, `PATCH /api/documents/{id}`, `POST /api/documents/{id}/reprocess`, `DELETE /api/documents/{id}`
- Exports: `GET /api/export?format=csv|json|xlsx`
- Single-document exports: `GET /api/documents/{id}/export?format=csv|json|xlsx&view=object|list`

## Security and operational notes

- Replace `JWT_SECRET` before exposing the service to a network. It signs sessions, HMAC-hashes OTP codes, and derives the encryption key for saved Gemini API keys. If you rotate it, existing sessions become invalid and saved provider secrets may need to be re-entered.
- Keep SMTP credentials secret. Use an app password or SMTP credential with send-only access where your provider supports it; do not commit `.env` to source control.
- Use HTTPS behind a reverse proxy in production. Restrict Postgres and Ollama network exposure.
- Uploads are stored in `./uploads` (Docker) or the project `uploads/` directory (local). Back up and retention-manage this directory alongside your database.
- Gemini API keys are encrypted in the database using a key derived from `JWT_SECRET`; they are not returned to the browser after saving.
- No email receiving server is configured: EML content can be uploaded, but each mailbox is not an operational inbound email address.
- Email attachments embedded inside `.eml` messages are currently not unpacked. Upload attachments separately.
- The OCR setup includes English only in the Docker image. Install other Tesseract language packs to OCR additional languages.
- AI output can be wrong. Confidence is a model estimate, not a guarantee; verify business-critical values before exporting.
- Workflow CRUD/toggles are available, but rule execution, webhook delivery, retries and third-party connectors are not implemented.
- This project does not yet include background job queues, automatic document retention, audit logging, SSO, role-based access, rate limiting or production-grade malware scanning. Add these before a public multi-tenant deployment.

## Troubleshooting

**Ollama cannot connect:** verify that Ollama is running, that `ollama list` shows the requested model, and that the base URL is reachable from the web container. For local Python, use `localhost`; inside Docker, use `host.docker.internal`.

**Ollama is slow on a CPU-only PC:** use `qwen2.5:1.5b` or `qwen2.5:3b`, keep mailbox mode in Auto/Text, and avoid sending page images unless required. Docly's project defaults use a 4K context budget, a 512-token generation cap, and a 30-second primary request timeout, with values adjustable in `.env`. Scanned PDFs and images should use Tesseract OCR; Vision mode needs a vision-capable model and can be much slower on CPU.

**Scanned PDF extracts no text:** check Tesseract is installed and the language pack matches the document, or use a vision-capable model in Vision mode.

**Gemini key no longer works:** check the key, API project, enabled API access, model availability and quota in Google AI Studio.

## Account menu and authentication storage

The account card at the bottom of the sidebar opens the account menu. It displays the signed-in name and email, links to Settings and API Documentation (`/docs`), shows the API health endpoint (`/api/health`), and provides a working **Log out** action. Logging out clears the browser's Docly session token and returns the user to the email OTP screen. It does not delete the user account, documents, mailboxes, or workspace data.

Authentication data is stored as follows:

- **All normal runs (Docker or local Python):** SQLite file `data/docly.db` inside the project folder. Docker Compose binds `./data` to `/app/data`, so the database is a regular file you can back up with File Explorer.
- **`users` table:** user ID, display name, email address, workspace name, account creation time and last successful OTP sign-in time. A `password_hash` placeholder remains for schema compatibility; Docly login is OTP-only and users do not create or use a password.
- **`email_otps` table:** email address, HMAC hash of the one-time code, requesting IP, creation/expiry times, attempt count and consumed time. The plaintext OTP is not stored in the database.
- **Admin Users page:** set your login email in `ADMIN_EMAILS` in `.env`. After signing in with that address, click the profile menu → **Manage users** or the sidebar **Users** item. This page lists registered accounts and last successful sign-ins; no SQL or Docker command is needed to inspect who has signed in.
- **Browser:** the signed 24-hour session JWT is stored in `localStorage` under `docly_token`. The app sends it as a Bearer token to protected API endpoints. Logging out removes this browser copy.
- **Uploaded files:** stored in the `uploads` folder, also mounted to the host in Docker Compose.

Keep `JWT_SECRET` private and persistent. Changing it invalidates existing sessions and also prevents existing OTP hashes from validating.
