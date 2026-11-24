"""Extraction locale de CV. Le document reste une proposition, jamais une vérité automatique."""

import io
import re
from pathlib import Path
from zipfile import ZipFile

MAX_CV_BYTES = 6 * 1024 * 1024


class CvExtractionError(ValueError):
    pass


def extract_cv_text(filename: str, data: bytes) -> str:
    """Extraire le texte sans exécuter de contenu actif ni requête externe."""
    if not data or len(data) > MAX_CV_BYTES:
        raise CvExtractionError("CV vide ou supérieur à 6 Mo")
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise CvExtractionError("Le fichier n'est pas un PDF valide")
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted or len(reader.pages) > 30:
                raise CvExtractionError("PDF protégé ou trop long (30 pages maximum)")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except CvExtractionError:
            raise
        except Exception as exc:
            raise CvExtractionError("Impossible de lire le PDF") from exc
    elif suffix == ".docx":
        if not data.startswith(b"PK"):
            raise CvExtractionError("Le fichier n'est pas un DOCX valide")
        try:
            # Un petit DOCX peut contenir des fichiers ZIP géants après extraction.
            with ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len(members) > 1200 or sum(item.file_size for item in members) > 20_000_000:
                    raise CvExtractionError("DOCX trop volumineux après décompression")
            from docx import Document

            document = Document(io.BytesIO(data))
            text = "\n".join(
                [p.text for p in document.paragraphs]
                + [
                    cell.text
                    for table in document.tables
                    for row in table.rows
                    for cell in row.cells
                ]
            )
        except CvExtractionError:
            raise
        except Exception as exc:
            raise CvExtractionError("Impossible de lire le DOCX") from exc
    else:
        raise CvExtractionError("Seuls les fichiers PDF et DOCX sont acceptés")
    text = re.sub(r"[\t ]+", " ", text)
    text = re.sub(r"\n{4,}", "\n\n", text).strip()
    if len(text) < 40:
        raise CvExtractionError("Texte insuffisant : PDF scanné ou CV illisible")
    return text[:100000]


# Heuristiques conservatrices, sans inventer d'expériences ni de durées.
_SKILLS = (
    "Python",
    "SQL",
    "PyTorch",
    "TensorFlow",
    "Scikit-learn",
    "Docker",
    "Git",
    "Kubernetes",
    "FastAPI",
    "Pandas",
    "NumPy",
    "OpenCV",
    "AWS",
    "Azure",
    "GCP",
    "LangChain",
    "Hugging Face",
    "Transformers",
    "Spark",
    "Airflow",
    "MLflow",
    "PostgreSQL",
    "C++",
    "Java",
    "R",
    "Power BI",
    "Linux",
    "NLP",
    "RAG",
)


def propose_cv_data(text: str) -> dict:
    detected = [
        skill
        for skill in _SKILLS
        if re.search(r"(?<![\w])" + re.escape(skill) + r"(?![\w])", text, re.I)
    ]
    section_aliases = {
        "experiences": (
            "expériences professionnelles",
            "experience professionnelle",
            "experience",
            "expériences",
        ),
        "projects": ("projets", "projects", "réalisations"),
        "education": ("formation", "formations", "education", "études"),
    }
    sections: dict[str, str] = {}
    current = "other"
    buckets: dict[str, list[str]] = {"other": []}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        normalized = line.casefold().strip(" :—-•")
        match = next(
            (name for name, aliases in section_aliases.items() if normalized in aliases), None
        )
        if match:
            current = match
            buckets.setdefault(current, [])
        else:
            buckets.setdefault(current, []).append(line)
    for key in section_aliases:
        sections[key] = "\n".join(buckets.get(key, []))[:15000]
    return {"skills": detected, "sections": sections, "text_excerpt": text[:6000]}
