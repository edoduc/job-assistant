"""Compilation pdfLaTeX isolée : environnement épuré, limites, contrôle « une page A4 »."""

import asyncio
import io
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

MAX_TEX_BYTES = 200_000
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_LOG_CHARS = 200_000
A4_POINTS = (595.276, 841.89)
A4_TOLERANCE = 3.0
OVERFULL_LIMIT_PT = 4.0
PASS_TIMEOUT_SECONDS = 45
JOB_ID = re.compile(r"[0-9a-f]{32}")
PDFLATEX_ARGS = (
    "-no-shell-escape",
    "-interaction=nonstopmode",
    "-halt-on-error",
    "-file-line-error",
    "cv.tex",
)


class CompilerUnavailable(RuntimeError):
    """Aucun environnement de compilation isolé n'est disponible."""


@dataclass
class CompileResult:
    ok: bool
    pages: int = 0
    a4: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    header_text_overflow: bool = False
    header_contacts_overflow: bool = False
    overfull_pt: float = 0.0
    overfull_vbox_pt: float = 0.0
    remaining_vertical_pt: float | None = None
    log_excerpt: str = ""
    pdf: bytes | None = None

    @property
    def header_overflow(self) -> bool:
        return self.header_text_overflow or self.header_contacts_overflow

    def to_json(self) -> dict:
        return {key: value for key, value in self.__dict__.items() if key != "pdf"}

    @classmethod
    def from_json(cls, data: dict, pdf: bytes | None) -> "CompileResult":
        names = set(cls.__dataclass_fields__) - {"pdf"}
        return cls(**{key: value for key, value in data.items() if key in names}, pdf=pdf)


def failure(message: str) -> CompileResult:
    return CompileResult(ok=False, errors=[message])


def inspect_log(log: str) -> dict:
    errors = [
        line.strip()[:220]
        for line in log.splitlines()
        if re.match(r"^(?:\./)?cv\.tex:\d+:", line) or line.startswith("! ")
    ][:5]
    overfull = [float(value) for value in re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide", log)]
    overfull_vbox = [
        float(value)
        for value in re.findall(r"Overfull \\vbox \(([\d.]+)pt too high", log)
    ]
    remaining_vertical = re.search(r"CV_REMAINING_VERTICAL_PT:([\d.]+)pt", log)
    return {
        "errors": errors,
        "header_text_overflow": "CV_HEADER_OVERFLOW: title or subtitle" in log,
        "header_contacts_overflow": "CV_HEADER_OVERFLOW: contact" in log,
        "overfull_pt": max(overfull, default=0.0),
        "overfull_vbox_pt": max(overfull_vbox, default=0.0),
        "remaining_vertical_pt": float(remaining_vertical.group(1))
        if remaining_vertical
        else None,
    }


def inspect_pdf(pdf: bytes) -> tuple[int, bool]:
    reader = PdfReader(io.BytesIO(pdf))
    pages = len(reader.pages)
    if not pages:
        return 0, False
    box = reader.pages[0].mediabox
    width, height = float(box.width), float(box.height)
    a4 = abs(width - A4_POINTS[0]) <= A4_TOLERANCE and abs(height - A4_POINTS[1]) <= A4_TOLERANCE
    return pages, a4


def _clean_env(workdir: Path) -> dict[str, str]:
    """Environnement minimal : aucun secret hérité, accès fichiers TeX en mode paranoïaque."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(workdir),
        "TMPDIR": str(workdir),
        "TEXMFHOME": str(workdir / "texmf-home"),
        "TEXMFVAR": str(workdir / "texmf-var"),
        "TEXMFCONFIG": str(workdir / "texmf-config"),
        "openin_any": "p",
        "openout_any": "p",
        "shell_escape": "f",
        "LANG": "C.UTF-8",
        "SOURCE_DATE_EPOCH": "0",
    }
    for key in ("SYSTEMROOT", "TEMP", "TMP"):  # requis par les outils TeX sous Windows
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _resource_limits(cpu_seconds: int):
    if os.name != "posix":
        return None
    import resource

    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (20 * 1024 * 1024, 20 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))

    return apply


class LocalCompiler:
    """Exécute pdflatex dans un dossier privé temporaire, sans shell, avec limites."""

    def __init__(self, command: list[str] | None = None) -> None:
        self.command = command or [os.getenv("CV_PDFLATEX", "pdflatex")]

    def unavailable_reason(self) -> str | None:
        if shutil.which(self.command[0]) is None:
            return "pdflatex est introuvable : installer TeX Live ou utiliser le service Docker."
        return None

    def compile_sync(self, tex: str, photo: bytes | None) -> CompileResult:
        data = tex.encode("utf-8")
        if len(data) > MAX_TEX_BYTES:
            return failure("Le code LaTeX dépasse la taille maximale autorisée (200 Ko).")
        if photo is not None and len(photo) > MAX_PHOTO_BYTES:
            return failure("La photo dépasse la taille maximale autorisée (5 Mo).")
        reason = self.unavailable_reason()
        if reason:
            raise CompilerUnavailable(reason)
        workdir = Path(tempfile.mkdtemp(prefix="cv-"))
        try:
            (workdir / "cv.tex").write_bytes(data)
            if photo is not None:
                (workdir / "photo.jpg").write_bytes(photo)
            return self._run(workdir)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _run(self, workdir: Path) -> CompileResult:
        env = _clean_env(workdir)
        limits = _resource_limits(PASS_TIMEOUT_SECONDS + 10)
        for _ in range(2):  # deux passes : positionnement du bandeau (TikZ « remember picture »)
            try:
                process = subprocess.run(
                    [*self.command, *PDFLATEX_ARGS],
                    cwd=workdir,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=PASS_TIMEOUT_SECONDS,
                    shell=False,
                    check=False,
                    preexec_fn=limits,
                )
            except subprocess.TimeoutExpired:
                return failure("Délai de compilation dépassé.")
            if process.returncode != 0:
                break
        log_path = workdir / "cv.log"
        log = ""
        if log_path.is_file():
            log = log_path.read_text(encoding="utf-8", errors="replace")[:MAX_LOG_CHARS]
        findings = inspect_log(log)
        pdf_path = workdir / "cv.pdf"
        pdf = None
        produced = pdf_path.is_file() and pdf_path.stat().st_size <= MAX_PDF_BYTES
        if process.returncode == 0 and produced:
            pdf = pdf_path.read_bytes()
        pages, a4 = inspect_pdf(pdf) if pdf else (0, False)
        errors = list(findings["errors"])
        if process.returncode != 0 and not errors:
            errors.append("La compilation LaTeX a échoué.")
        warnings = []
        if findings["overfull_pt"] >= OVERFULL_LIMIT_PT:
            warnings.append(f"Ligne trop large de {findings['overfull_pt']:.1f} pt (débordement).")
        if findings["overfull_vbox_pt"] >= OVERFULL_LIMIT_PT:
            warnings.append(
                f"Bloc trop haut de {findings['overfull_vbox_pt']:.1f} pt (débordement vertical)."
            )
        ok = (
            pdf is not None
            and pages == 1
            and a4
            and not errors
            and not findings["header_text_overflow"]
            and not findings["header_contacts_overflow"]
            and findings["overfull_pt"] < OVERFULL_LIMIT_PT
            and findings["overfull_vbox_pt"] < OVERFULL_LIMIT_PT
        )
        excerpt = "\n".join(log.splitlines()[-40:])
        return CompileResult(
            ok=ok,
            pages=pages,
            a4=a4,
            errors=errors,
            warnings=warnings,
            header_text_overflow=findings["header_text_overflow"],
            header_contacts_overflow=findings["header_contacts_overflow"],
            overfull_pt=findings["overfull_pt"],
            overfull_vbox_pt=findings["overfull_vbox_pt"],
            remaining_vertical_pt=findings["remaining_vertical_pt"],
            log_excerpt=excerpt,
            pdf=pdf,
        )

    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        return await asyncio.to_thread(self.compile_sync, tex, photo)


def read_regular_file(path: Path, limit: int) -> bytes | None:
    """Lit un fichier ordinaire sans suivre de lien symbolique ; None s'il est absent."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ValueError("Fichier de demande invalide ou trop volumineux")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read(limit + 1)


def _open_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path, 0o777)


class ServiceCompiler:
    """Client du service isolé : échange par dossiers partagés, sans réseau."""

    def __init__(self, jobs_dir: Path, timeout: float = 150.0) -> None:
        self.jobs_dir = jobs_dir
        self.timeout = timeout

    def unavailable_reason(self) -> str | None:
        beat = self.jobs_dir / "worker.alive"
        try:
            fresh = time.time() - beat.stat().st_mtime < 20
        except OSError:
            fresh = False
        if not fresh:
            return (
                "Le service de compilation LaTeX ne répond pas : "
                "démarrer `docker compose up -d latex-compiler`."
            )
        return None

    def _write_request(self, job: str, tex: str, photo: bytes | None) -> None:
        inbox = self.jobs_dir / "in"
        _open_dir(inbox)
        staging = inbox / f".tmp-{job}"
        staging.mkdir(parents=True)
        (staging / "cv.tex").write_text(tex, encoding="utf-8")
        if photo is not None:
            (staging / "photo.jpg").write_bytes(photo)
        if os.name == "posix":
            os.chmod(staging, 0o777)
            for item in staging.iterdir():
                os.chmod(item, 0o666)
        os.replace(staging, inbox / job)

    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        reason = self.unavailable_reason()
        if reason:
            raise CompilerUnavailable(reason)
        job = uuid.uuid4().hex
        await asyncio.to_thread(self._write_request, job, tex, photo)
        result_dir = self.jobs_dir / "out" / job
        deadline = time.monotonic() + self.timeout
        try:
            while time.monotonic() < deadline:
                if (result_dir / "result.json").is_file():
                    return await asyncio.to_thread(self._read_result, result_dir)
                await asyncio.sleep(0.25)
            return failure("Le service de compilation n'a pas répondu à temps.")
        finally:
            shutil.rmtree(self.jobs_dir / "in" / job, ignore_errors=True)
            shutil.rmtree(result_dir, ignore_errors=True)

    @staticmethod
    def _read_result(result_dir: Path) -> CompileResult:
        import json

        data = json.loads((result_dir / "result.json").read_text(encoding="utf-8"))
        pdf = read_regular_file(result_dir / "cv.pdf", MAX_PDF_BYTES)
        return CompileResult.from_json(data, pdf)


def process_job(jobs_dir: Path, job: str, compiler: LocalCompiler) -> None:
    """Compile une demande, publie le résultat, puis supprime immédiatement l'entrée privée."""
    import json

    source = jobs_dir / "in" / job
    try:
        tex = read_regular_file(source / "cv.tex", MAX_TEX_BYTES)
        photo = read_regular_file(source / "photo.jpg", MAX_PHOTO_BYTES)
        if tex is None:
            result = failure("Demande de compilation incomplète.")
        else:
            result = compiler.compile_sync(tex.decode("utf-8", errors="replace"), photo)
    except CompilerUnavailable as error:
        result = failure(str(error))
    except (OSError, ValueError):
        result = failure("Demande de compilation invalide.")
    staging = jobs_dir / "out" / f".tmp-{job}"
    _open_dir(jobs_dir / "out")
    staging.mkdir(parents=True, exist_ok=True)
    if result.pdf:
        (staging / "cv.pdf").write_bytes(result.pdf)
    (staging / "result.json").write_text(json.dumps(result.to_json()), encoding="utf-8")
    if os.name == "posix":
        os.chmod(staging, 0o777)
        for item in staging.iterdir():
            os.chmod(item, 0o666)
    os.replace(staging, jobs_dir / "out" / job)
    shutil.rmtree(source, ignore_errors=True)


def sweep(jobs_dir: Path, max_age: float = 600.0) -> None:
    """Supprime les demandes et résultats abandonnés."""
    now = time.time()
    for name in ("in", "out"):
        folder = jobs_dir / name
        if not folder.is_dir():
            continue
        for entry in folder.iterdir():
            try:
                if now - entry.stat().st_mtime > max_age:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue


def default_compiler() -> LocalCompiler | ServiceCompiler:
    mode = os.getenv("CV_COMPILER_MODE", "").strip().lower()
    if mode == "service":
        return ServiceCompiler(Path(os.getenv("CV_JOBS_DIR", "data/cv-jobs")))
    if mode == "local":
        if os.getenv("CV_ALLOW_LOCAL_COMPILE") != "1":
            raise CompilerUnavailable(
                "La compilation locale n'est pas isolée du système : "
                "définir CV_ALLOW_LOCAL_COMPILE=1 pour l'autoriser explicitement."
            )
        return LocalCompiler()
    raise CompilerUnavailable(
        "Compilateur LaTeX non configuré : définir CV_COMPILER_MODE=service "
        "(service Docker isolé, recommandé)."
    )
