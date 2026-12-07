"""Service de compilation LaTeX isolé : traite les demandes déposées dans un dossier partagé."""

import argparse
import os
import time
from pathlib import Path

from job_assistant.cv.compiler import JOB_ID, LocalCompiler, _open_dir, process_job, sweep


def serve(jobs_dir: Path, *, poll_seconds: float = 0.3, once: bool = False) -> None:
    compiler = LocalCompiler()
    _open_dir(jobs_dir / "in")
    _open_dir(jobs_dir / "out")
    last_sweep = 0.0
    while True:
        (jobs_dir / "worker.alive").write_text(str(time.time()), encoding="utf-8")
        if time.time() - last_sweep > 60:
            sweep(jobs_dir)
            last_sweep = time.time()
        pending = [
            entry.name
            for entry in sorted((jobs_dir / "in").iterdir())
            if JOB_ID.fullmatch(entry.name) and not (jobs_dir / "out" / entry.name).exists()
        ]
        for job in pending:
            process_job(jobs_dir, job, compiler)
        if once:
            return
        time.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="Service de compilation LaTeX pour les CV")
    parser.add_argument("--jobs-dir", default=os.getenv("CV_JOBS_DIR", "/jobs"))
    args = parser.parse_args()
    serve(Path(args.jobs_dir))


if __name__ == "__main__":
    main()
