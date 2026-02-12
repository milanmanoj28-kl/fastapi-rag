from fastapi import FastAPI, UploadFile, File
from pydantic import BaseModel
from pathlib import Path
import uuid
import fitz
from sentence_transformers import SentenceTransformer
import chromadb
from groq import Groq

# ---------------- SETUP ----------------
app = FastAPI(title="RAG Document Chat API")

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)

# Load embedding model ONCE
model = SentenceTransformer("all-MiniLM-L6-v2")

# Chroma vector DB (in-memory for simplicity)
chroma = chromadb.Client()
collection = chroma.get_or_create_collection("documents")

import os
from groq import Groq

groq = Groq(api_key=os.getenv("GROQ_API_KEY"))


# ---------------- HELPERS ----------------

def extract_text_from_pdf(pdf_path: str) -> str:
    doc = fitz.open(pdf_path)
    text = ""
    for page in doc:
        text += page.get_text() + "\n"
    return text

def chunk_text(text: str, size: int = 400):
    words = text.split()
    return [" ".join(words[i:i+size]) for i in range(0, len(words), size)]

# ---------------- REQUEST MODEL ----------------

class ChatRequest(BaseModel):
    doc_id: str
    question: str

# ---------------- ENDPOINTS ----------------

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/documents")
async def upload_document(file: UploadFile = File(...)):

    doc_id = str(uuid.uuid4())
    save_path = UPLOAD_DIR / f"{doc_id}.pdf"

    # Save file
    contents = await file.read()
    save_path.write_bytes(contents)

    # Extract + chunk
    text = extract_text_from_pdf(str(save_path))
    chunks = chunk_text(text)

    # Create embeddings
    embeddings = model.encode(chunks)

    # Store in Chroma
    ids = [f"{doc_id}_{i}" for i in range(len(chunks))]

    collection.add(
        ids=ids,
        documents=chunks,
        embeddings=embeddings.tolist(),
        metadatas=[{"doc_id": doc_id, "chunk_index": i} for i in range(len(chunks))]
    )

    print(f"Indexed {len(chunks)} chunks for document {doc_id}")

    return {
        "doc_id": doc_id,
        "chunks_indexed": len(chunks),
        "message": "Document uploaded and indexed successfully."
    }

@app.post("/chat")
def chat(req: ChatRequest):

    # Convert question to embedding
    q_emb = model.encode([req.question])[0]

    # Retrieve top 3 relevant chunks
    results = collection.query(
        query_embeddings=[q_emb.tolist()],
        n_results=3
    )

    context = "\n".join(results["documents"][0])

    prompt = f"""
    Use ONLY this context to answer the question.
    If not found, say: "Not in document".

    Context:
    {context}

    Question:
    {req.question}
    """

    response = groq.chat.completions.create(
        model="llama-3.1-8b-instant",
        messages=[{"role":"user","content":prompt}]
    )

    answer = response.choices[0].message.content

    return {
        "doc_id": req.doc_id,
        "answer": answer,
        "sources": results["documents"][0]
    }
