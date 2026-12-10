"""
Advanced Ingest for Level 4.
Reads 12 documents (including PDF), extracts metadata, and creates chunks.
"""
import json
import re
from pathlib import Path
import pdfplumber
from sentence_transformers import SentenceTransformer
import db

DOCS_FOLDER = Path(__file__).parent / "documents"
print("Loading embedding model...")
model = SentenceTransformer('all-MiniLM-L6-v2')

def extract_date_from_filename(filename):
    """Extract date from ai_meeting_notes_2026-10-20.md -> 2026-10-20"""
    match = re.search(r'(\d{4}-\d{2}-\d{2})', filename)
    return match.group(1) if match else None

def get_document_type(filename):
    """Classify document type based on filename."""
    if "meeting_notes" in filename: return "notes"
    if "policy" in filename: return "policy"
    if "guide" in filename: return "guide"
    if "directory" in filename: return "directory"
    if "calendar" in filename: return "calendar"
    if "handbook" in filename: return "handbook"
    return "unknown"

def read_markdown(file_path):
    return file_path.read_text(encoding="utf-8")

def read_pdf(file_path):
    text = ""
    with pdfplumber.open(file_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                # Remove headers and footers
                lines = page_text.split("\n")
                cleaned = [l for l in lines if not l.strip().startswith("Page ") and not l.strip().startswith("Mock Handbook | Version")]
                text += "\n".join(cleaned) + "\n"
    return text

def chunk_by_section_with_max(text, max_size=1500):
    """Split by headings (##, numbers, Appendix, Decisions)."""
    # Start a new chunk at Appendix B, Decisions, and related headings.
    pattern = r'\n(?=(?:#+ |\d+\.\d*\s|Appendix\s+[A-Z]|Decisions|Updates|Action items))'
    sections = re.split(pattern, text.strip(), flags=re.IGNORECASE)
    chunks = []
    for sec in sections:
        sec = sec.strip()
        if not sec: continue

        lines = sec.split("\n")
        title = "Unknown"
        if lines:
            first_line = lines[0].replace("#", "").strip()
            if first_line.startswith("Appendix") or first_line.startswith("Decisions") or first_line.startswith("Updates") or first_line.startswith("Action items"):
                title = first_line
            elif re.match(r'\d+\.', first_line):
                title = first_line
            elif len(first_line) < 60:
                title = first_line

        if len(sec) <= max_size:
            chunks.append({"section": title, "text": sec})
        else:
            for i in range(0, len(sec), max_size):
                chunks.append({"section": f"{title} (part {i//max_size + 1})", "text": sec[i:i+max_size]})
    chunks = [c for c in chunks if len(c["text"].strip()) > 60]
    return chunks

def chunk_pdf_smart(text, max_size=1500):
    """Special chunking for PDF that splits on Appendix and major sections."""
    # Split on Appendix or numbered sections like 9.2 and 10.
    pattern = r'\n(?=(?:Appendix\s+[A-Z]|\d+\.\s|\d+\.\d+\s))'
    sections = re.split(pattern, text.strip(), flags=re.IGNORECASE)

    chunks = []
    for sec in sections:
        sec = sec.strip()
        if not sec: continue

        lines = sec.split("\n")
        title = "Unknown"
        if lines:
            first_line = lines[0].strip()
            if first_line.startswith("Appendix") or re.match(r'\d+\.', first_line):
                title = first_line
            elif len(first_line) < 60:
                title = first_line

        if len(sec) <= max_size:
            chunks.append({"section": title, "text": sec})
        else:
            # Split long sections while retaining the section title in metadata.
            for i in range(0, len(sec), max_size):
                chunks.append({"section": f"{title} (part {i//max_size + 1})", "text": sec[i:i+max_size]})
    chunks = [c for c in chunks if len(c["text"].strip()) > 60]
    return chunks

def ingest():
    # 1. Clear old chunks
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM dbo.DocumentChunks")
        conn.commit()

    files = list(DOCS_FOLDER.glob("*.md")) + list(DOCS_FOLDER.glob("*.pdf"))
    if not files:
        print("No files found.")
        return

    total_chunks = 0
    for file_path in files:
        filename = file_path.name
        print(f"Processing {filename}...")

        # 2. Read content
        if file_path.suffix == ".pdf":
            text = read_pdf(file_path)
            chunks = chunk_pdf_smart(text)
        else:
            text = read_markdown(file_path)
            chunks = chunk_by_section_with_max(text)

        # 3. Get metadata
        doc_type = get_document_type(filename)
        doc_date = extract_date_from_filename(filename)

        # 5. Save to DB
        for index, chunk in enumerate(chunks):
            embedding = model.encode(chunk["text"]).tolist()
            embedding_json = json.dumps(embedding)

            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO dbo.DocumentChunks 
                    (document_name, chunk_index, chunk_text, embedding, section_title, document_type, document_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, filename, index, chunk["text"], embedding_json, chunk["section"], doc_type, doc_date)
                conn.commit()
            total_chunks += 1

    print(f"Done! Successfully ingested {total_chunks} chunks from {len(files)} files.")

if __name__ == "__main__":
    ingest()