# Packaging notes

`crm-sales-analyst.zip` is built from `crm-sales-analyst/` with the standard
`SKILL.md` layout:

```
crm-sales-analyst/
  SKILL.md  README.md  LICENSE (MIT)
  scripts/  references/  tests/ (fixtures, test_*.py, e2e_transcript.md)
```

It excludes `__pycache__/`, `.pytest_cache/`, `.crm_skill/` and `*.pyc`.
The zip is a build artefact and is git-ignored. Rebuild it with:

```bash
python - <<'PY'
import os, zipfile
EXCL = {"__pycache__", ".pytest_cache", ".crm_skill"}
with zipfile.ZipFile("crm-sales-analyst.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk("crm-sales-analyst"):
        dirs[:] = sorted(d for d in dirs if d not in EXCL)
        for f in sorted(files):
            if not f.endswith(".pyc"):
                p = os.path.join(root, f)
                z.write(p, p.replace(os.sep, "/"))
PY
```

## Agensi: what I do not know

There was no `AGENSI_REQUIREMENTS.md`, so I followed none of their rules. I
did not guess them. These points are open:

1. Whether they accept a `.zip`, a git repository URL, or a different archive layout
   (for example a top-level folder vs. files at the root of the zip).
2. Which `SKILL.md` frontmatter fields they require or allow beyond `name` and
   `description` (version, author, license, tags, icon, compatibility).
3. Which licences they accept. An MIT `LICENSE` is included; whether they require a
   specific licence or a licence field in the frontmatter is unknown.
4. Whether `tests/` (including the e2e transcript, whose home-directory paths are
   redacted) should ship in the listing or be stripped.
5. How they declare runtime dependencies (here: Python ≥ 3.10 and `pandas`), and
   whether pandas is allowed in their security scan.
6. What their security scan checks, and whether it flags `sqlite3` or a test
   suite that uses `subprocess` (tests only; the scripts have none).
7. Size limits, the required README sections, screenshots, pricing or listing metadata.
8. Whether a skill must declare that it handles personal data, and how.
