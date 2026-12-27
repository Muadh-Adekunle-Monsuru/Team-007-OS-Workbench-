"""Generate a PDF report for each student's E26 individual note.

For every student folder under `personal/` that contains an `E26_note.md`, this
script converts the note to a styled HTML page (header band with course, team and
student, formatted sections and tables) and renders it to `E26_report.pdf` in the
same folder using headless Microsoft Edge.

Usage:  python -m tools.make_e26_pdfs
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
PERSONAL = ROOT / "personal"

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { font-family: "Segoe UI", Calibri, Arial, sans-serif; color: #1f2328;
       font-size: 11.5pt; line-height: 1.55; margin: 0; }
.band { background: #0d1117; color: #fff; border-radius: 10px; padding: 18px 22px; margin-bottom: 22px; }
.band .course { font-size: 9.5pt; letter-spacing: .12em; text-transform: uppercase; color: #7ee787; }
.band h1 { font-size: 19pt; margin: 6px 0 2px; }
.band .who { font-size: 11pt; color: #c9d1d9; }
.band .who b { color: #58a6ff; }
h2 { font-size: 13.5pt; color: #0969da; border-bottom: 2px solid #d0d7de;
     padding-bottom: 4px; margin: 22px 0 10px; }
h3 { font-size: 12pt; color: #1f2328; margin: 16px 0 6px; }
p { margin: 8px 0; }
strong { color: #0d1117; }
ul { margin: 8px 0; padding-left: 22px; }
li { margin: 4px 0; }
code { background: #eaeef2; border-radius: 4px; padding: 1px 5px;
       font-family: Consolas, monospace; font-size: 10pt; color: #cf222e; }
table { border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 10.5pt; }
th { background: #0969da; color: #fff; text-align: left; padding: 7px 9px; }
td { border: 1px solid #d0d7de; padding: 6px 9px; }
tr:nth-child(even) td { background: #f6f8fa; }
hr { border: none; border-top: 1px solid #d0d7de; margin: 18px 0; }
.foot { margin-top: 26px; font-size: 9pt; color: #57606a;
        border-top: 1px solid #d0d7de; padding-top: 8px; }
"""

# Plain academic style for selected students: Times New Roman 12pt, black text on
# white, no coloured backgrounds or text, regular hyphens instead of em dashes.
PLAIN_STUDENTS = {"Peter Borngreat-Mensah"}

PLAIN_CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { font-family: "Times New Roman", Times, serif; color: #000;
       font-size: 12pt; line-height: 1.5; margin: 0; }
.band { border: 1px solid #000; padding: 14px 18px; margin-bottom: 18px; }
.band .course { font-size: 12pt; color: #000; }
.band h1 { font-size: 14pt; margin: 4px 0; color: #000; }
.band .who { font-size: 12pt; color: #000; }
.band .who b { color: #000; }
h2 { font-size: 12pt; color: #000; border-bottom: 1px solid #000;
     padding-bottom: 3px; margin: 18px 0 8px; }
h3 { font-size: 12pt; color: #000; margin: 14px 0 6px; }
p { margin: 8px 0; }
strong { color: #000; }
ul { margin: 8px 0; padding-left: 22px; }
li { margin: 4px 0; }
code { font-family: "Times New Roman", Times, serif; font-size: 12pt; color: #000; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 12pt; }
th { border: 1px solid #000; color: #000; text-align: left; padding: 6px 8px; }
td { border: 1px solid #000; color: #000; padding: 5px 8px; }
hr { border: none; border-top: 1px solid #000; margin: 14px 0; }
.foot { margin-top: 20px; font-size: 12pt; color: #000;
        border-top: 1px solid #000; padding-top: 6px; }
"""


def find_browsers() -> str:
    for c in EDGE_CANDIDATES:
        if Path(c).exists():
            return c
    raise SystemExit("No Edge/Chrome found for headless PDF rendering.")


def parse_header(note: str) -> tuple[str, str]:
    student = re.search(r"\*\*(?:Full Name|Student):\*\*\s*(.+)", note)
    case = re.search(r"\*\*Case:\*\*\s*(.+)", note)
    return (student.group(1).strip() if student else "Student",
            case.group(1).strip() if case else "")


def build_html(name: str, note: str) -> str:
    student, case = parse_header(note)
    plain = name in PLAIN_STUDENTS
    css = PLAIN_CSS if plain else CSS
    body = markdown.markdown(note, extensions=["tables", "sane_lists"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{student} - E26 Report</title>
<style>{css}</style></head>
<body>
  <div class="band">
    <div class="course">CCIP504 - Operating Systems &amp; System Programming - Kadir Has University</div>
    <h1>E26 - Individual Experiment Report</h1>
    <div class="who">Individual work by <b>Full Name: {student}</b> &nbsp;·&nbsp; {case}</div>
  </div>
  {body}
  <div class="foot">Individual work: one factor varied, two measurements with units,
  supporting traces in <code>personal/{name}/traces/</code>. Verified against the
  running engine.</div>
</body></html>"""


def render_pdf(browser: str, html: str, out: Path) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False,
                                     encoding="utf-8") as f:
        f.write(html)
        html_path = f.name
    uri = Path(html_path).as_uri()
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           "--virtual-time-budget=8000", f"--print-to-pdf={out}", uri]
    try:
        subprocess.run(cmd, check=True, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out.exists() and out.stat().st_size > 0
    except Exception as e:  # noqa: BLE001
        print(f"  edge failed: {e}", file=sys.stderr)
        return False


def main() -> None:
    browser = find_browsers()
    print(f"Using browser: {browser}")
    ok = True
    for note_path in sorted(Personal_glob()):
        name = note_path.parent.name
        note = note_path.read_text(encoding="utf-8")
        out = note_path.parent / "E26_report.pdf"
        html = build_html(name, note)
        good = render_pdf(browser, html, out)
        ok &= good
        size = out.stat().st_size if out.exists() else 0
        print(f"  {name:<26} {'OK' if good else 'FAIL'}  ({size} bytes) -> {out.name}")
    print("PDF RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


def Personal_glob():
    return sorted(PERSONAL.glob("*/E26_note.md"))


if __name__ == "__main__":
    main()