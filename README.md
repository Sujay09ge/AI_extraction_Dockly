# AI_extraction_Dockly
Docly is a self-hostable document intake, extraction, human-review, and export application. It is inspired by common document-parsing workflows: a user uploads documents, Docly reads their contents, extracts useful fields and line items, allows a person to correct the results, and exports structured data.

Docly consists of:
•	A browser-based single-page interface served by FastAPI.
•	A Python/FastAPI backend for authentication, document processing, mailbox schemas, account settings, and exports.
•	A local SQLite database stored in the project folder.
•	An uploads/ directory containing original uploaded files.
•	A local Ollama adapter and a hosted Google Gemini adapter for AI extraction.
•	Local text extraction and Tesseract OCR, including layout-aware PDF extraction.
Docly is an independent implementation. It is not affiliated with, endorsed by, or a copy of Parseur.
1.1 Primary user workflow
1. A person enters an email address on the login screen.
2. Docly emails a six-digit, single-use code to that address.
3. The person verifies the code. A new account and workspace are created only after successful verification.
4. The user creates or chooses a mailbox with a field schema and extraction instructions.
5. The user uploads one or more supported files.
6. Docly extracts text, uses OCR when needed, runs local/source-grounded extraction, and optionally asks Ollama or Gemini for additional structured values.
7. The result is marked Processed, Review, or Failed.
8. The user reviews and edits extracted values, then downloads JSON, CSV, or Excel.


Project folder structure
docly/
├── main.py                         # FastAPI backend, models, routes and extraction pipeline
├── requirements.txt                # Python dependencies
├── run-docly.bat                   # Windows launcher; no Docker required
├── .env.example                    # Environment variable template
├── .env                            # Your private local configuration (create this)
├── README.md                       # Short project setup guide
├── Dockerfile                      # Optional Docker image definition
├── docker-compose.yml               # Optional Docker runtime and legacy migration profile
├── migrate_postgres_to_sqlite.py    # One-time legacy PostgreSQL to SQLite migration
├── data/
│   ├── docly.db                    # SQLite database created automatically
│   └── .gitkeep
├── uploads/
│   └── ...                         # Original uploaded documents
├── static/
│   ├── index.html                  # Application shell and login UI
│   ├── app.js                      # Frontend state, API calls and interactions
│   └── styles.css                  # Application styling
├── tests/
│   ├── test_smoke.py               # Backend smoke/regression tests
│   └── fixtures/
│       └── us_sample_invoice.pdf   # Synthetic invoice test fixture
└── docs/
    └── PROJECT_DOCUMENTATION.md   # This complete guide


1 Important files
•	`main.py`: source of truth for API routes, database models, authentication, extraction logic and export implementation.
•	`static/app.js`: login flow, navigation, document and mailbox screens, review editor, output menus, profile menu and API calls.
•	`static/index.html`: page structure and login modal/screen.
•	`static/styles.css`: responsive visual design and component styles.
•	`.env`: private runtime values. Do not commit or share it.
•	`data/docly.db`: the user and workspace database.
•	`uploads/`: actual source files uploaded by users.
•	`run-docly.bat`: preferred Windows startup method for local use.

First-time setup
1. Extract the project ZIP into a normal writable folder, for example C:\Docly.
2. Open that folder in File Explorer.
3. Copy .env.example and name the copy .env if .env does not already exist. The launcher also creates .env from the example on first run.
4. Edit .env using Notepad or another text editor.
5. Set a strong JWT_SECRET and set ADMIN_EMAILS to the email address that will be used for the administrator account.
6. Configure the SMTP settings (see Email OTP configuration (#7-email-otp-authentication)).
7. For local Ollama, set OLLAMA_BASE_URL=http://localhost:11434.
8. Double-click run-docly.bat.
9. On the first launch, the script creates .venv, installs requirements.txt, creates data/ and uploads/, then starts Uvicorn.
10. Open http://127.0.0.1:8000 in a browser.
The launcher installs the Python requirements once and reuses the virtual environment on later launches. Keep the console window open while using Docly. Closing it stops the local server.

3 Normal startup and shutdown
•	Start: double-click run-docly.bat.
•	Use: open http://127.0.0.1:8000.
•	Stop: focus the console window and press Ctrl+C, or close the window.
•	Restart after changing `.env`: stop the server and run run-docly.bat again.
The local Uvicorn process binds to 127.0.0.1, so it is intended for use on that computer, not direct public internet access

4 Manual startup (alternative)
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn main:app --host 127.0.0.1 --port 8000

