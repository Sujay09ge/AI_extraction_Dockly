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
