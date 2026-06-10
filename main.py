# """
# Resume Extractor API
# =====================
# FastAPI service that extracts structured data from a resume file (PDF or DOCX)
# given a file path on the server.

# Install:
#     pip install fastapi uvicorn pdfplumber pypdf python-docx

# Run:
#     uvicorn main:app --reload --port 8000

# Endpoints:
#     POST /extract-resume   — extract resume from a file path
#     GET  /health           — health check
# """

# from fastapi import FastAPI, HTTPException
# from pydantic import BaseModel
# import os

# from resume_extractor import parse_resume

# app = FastAPI(
#     title="Resume Extractor API",
#     description="Extract structured JSON data from PDF or DOCX resumes by file path.",
#     version="1.0.0",
# )


# # ── Request / Response models ─────────────────────────────────────────────────

# class ResumePathRequest(BaseModel):
#     file_path: str  # absolute or relative path to the resume file

#     model_config = {
#         "json_schema_extra": {
#             "example": {
#                 "file_path": "/resumes/john_doe.pdf"
#             }
#         }
#     }


# # ── Helper ────────────────────────────────────────────────────────────────────

# def extract_resume_from_path(file_path: str) -> dict:
#     """
#     Validate the file path and extract structured resume data.
#     Raises ValueError for invalid paths or unsupported formats.
#     """
#     SUPPORTED = {".pdf", ".docx", ".doc"}

#     if not os.path.exists(file_path):
#         raise ValueError(f"File not found: {file_path}")

#     if not os.path.isfile(file_path):
#         raise ValueError(f"Path is not a file: {file_path}")

#     ext = os.path.splitext(file_path)[1].lower()
#     if ext not in SUPPORTED:
#         raise ValueError(
#             f"Unsupported file type '{ext}'. Supported formats: PDF, DOCX, DOC"
#         )

#     return parse_resume(file_path)


# # ── Routes ────────────────────────────────────────────────────────────────────

# @app.post("/extract-resume", summary="Extract resume data from a file path")
# def extract_resume(request: ResumePathRequest):
#     """
#     Accepts a file path to a resume (PDF or DOCX) and returns structured JSON data.

#     Extracted fields include:
#     - name, current_title
#     - contact (email, phone, social media links)
#     - summary, education, experience, skills
#     - projects, certifications, awards, languages
#     - hobbies_interests, publications, volunteer_work, references
#     """
#     try:
#         data = extract_resume_from_path(request.file_path)
#         return {"success": True, "data": data}
#     except ValueError as e:
#         raise HTTPException(status_code=400, detail=str(e))
#     except Exception as e:
#         raise HTTPException(status_code=500, detail=f"Extraction failed: {str(e)}")


# @app.get("/health", summary="Health check")
# def health():
#     return {"status": "ok"}




from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from pathlib import Path
from datetime import datetime
import asyncio
import tempfile
import os
import re
import traceback

from resume_extractor import parse_resume
from routers.webrtc_routes import router as webhook_routers
app = FastAPI(
    title="Resume Extractor API",
    description="Extract structured JSON data from PDF or DOCX resumes by file path.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".doc"}


class ResumePathRequest(BaseModel):
    file_path: str

    model_config = {
        "json_schema_extra": {
            "example": {
                "file_path": "/home/user/resumes/resume.pdf"
            }
        }
    }


def validate_file(file_path: str) -> Path:
    path = Path(file_path)

    if not path.exists():
        raise ValueError(f"File not found: {file_path}")

    if not path.is_file():
        raise ValueError(f"Path is not a file: {file_path}")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '{path.suffix}'. "
            f"Supported formats: PDF, DOCX, DOC"
        )

    return path


def extract_resume_from_path(file_path: str) -> dict:
    validated_path = validate_file(file_path)
    return parse_resume(str(validated_path))


@app.post("/upload-resume")
async def upload_resume(file: UploadFile = File(...)):
    suffix = Path(file.filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Supported formats: PDF, DOCX, DOC",
        )

    safe_name = Path(file.filename).name
    safe_name = re.sub(r"[^A-Za-z0-9_.\- ]+", "_", safe_name)

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / safe_name
            tmp_path.write_bytes(await file.read())

            parsed = await asyncio.to_thread(extract_resume_from_path, str(tmp_path))

        return {
            "success": True,
            "filename": file.filename,
            "data": parsed,
        }

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Resume upload failed: {str(e)}",
        )
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@app.post("/extract-resume")
def extract_resume(request: ResumePathRequest):
    try:
        file_path = validate_file(request.file_path)

        return parse_resume(str(file_path))

    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

    except Exception as e:
        traceback.print_exc()

        raise HTTPException(
            status_code=500,
            detail=f"Extraction failed: {str(e)}"
        )

app.include_router(router=webhook_routers,prefix="/api/v2")


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "resume-extractor",
        "version": "2.0.0"
    }