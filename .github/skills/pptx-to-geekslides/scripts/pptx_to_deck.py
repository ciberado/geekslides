#!/usr/bin/env python3
"""Convert PowerPoint decks into GeekSlides decks, one folder per .pptx.

Stages. Each one reads the output of the previous stage from --work:

  render  .pptx -> .pdf (LibreOffice) -> one 1920x1080 PNG per slide (pdftoppm)
  ocr     PNG   -> one JSON file of text boxes per slide (RapidOCR)
  build   notes and titles from the .pptx, visible text from the OCR boxes
          -> <out>/<deck>/{README.md, config.json, cover.css, images/}
  check   structural validation of every built deck
  review  lists slides whose title or text should be compared with the PNG (does not fail)

Usage:
  pptx_to_deck.py all    --src DIR --work DIR --out DIR [--overrides FILE] [--only STEM ...]
  pptx_to_deck.py render --src DIR --work DIR [--only STEM ...]
  pptx_to_deck.py ocr    --work DIR [--only STEM ...] [--force]
  pptx_to_deck.py build  --src DIR --work DIR --out DIR [--overrides FILE] [--only STEM ...]
  pptx_to_deck.py check  --src DIR --out DIR [--only STEM ...]
  pptx_to_deck.py review --src DIR --work DIR [--overrides FILE] [--only STEM ...]

--only takes deck stems such as M04_InstructorDeck (the file name without .pptx).
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

RENDER_W, RENDER_H = 1920, 1080   # PNG size of every slide
TITLE_BAND = 120                  # px, top band where a title sits on a 1920x1080 render
FOOTER_TOP = 985                  # px, footer band (AWS logo, copyright, page number)
ROW_TOL = 0.6                     # boxes share a visual row when centers differ by < ROW_TOL * height
CELL_GAP = 100                    # px, horizontal gap that splits one row into cells
ROW_BAND = 25                     # px, tops in the same band are read left to right
MERGE_RATIO = 0.75                # segments form one paragraph when the gap < MERGE_RATIO * text height

COVER_CSS = """/* Full-screen slide image. The slide's only visible element is the embedded screenshot. */
section.content.fullscreen-image {
  padding: 0;
}

section.content.fullscreen-image .block-image {
  position: absolute;
  inset: 0;
  margin: 0;
}

section.content.fullscreen-image .block-image img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
"""


class Overrides:
    """Manual corrections loaded from --overrides (JSON). All keys are optional."""

    def __init__(self, path=None):
        self.corrections = {}          # OCR word join or misread -> correct text (whole tokens)
        self.icon_lines = set()        # OCR lines that are icon glyphs, dropped from content
        self.titles = {}               # (stem, slide number) -> title
        self.content = {}              # (stem, slide number) -> list of content lines
        if path:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.corrections = data.get("corrections", {})
            self.icon_lines = set(data.get("icon_lines", []))
            for stem, slides in data.get("titles", {}).items():
                for n, value in slides.items():
                    self.titles[(stem, int(n))] = value
            for stem, slides in data.get("content", {}).items():
                for n, lines in slides.items():
                    self.content[(stem, int(n))] = lines


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def pptx_files(src, only):
    files = sorted(glob.glob(os.path.join(src, "*.pptx")))
    if only:
        wanted = set(only)
        files = [f for f in files if os.path.splitext(os.path.basename(f))[0] in wanted]
    if not files:
        die(f"no .pptx files found in {src} (after --only filter)")
    return files


def stem_of(path):
    return os.path.splitext(os.path.basename(path))[0]


def page_number(png_name):
    m = re.search(r"-(\d+)\.png$", png_name)
    return int(m.group(1)) if m else None


def png_path(work, stem, n):
    for path in glob.glob(os.path.join(work, "png", f"{stem}-*.png")):
        if page_number(path) == n:
            return path
    die(f"no PNG for {stem} slide {n}; run the render stage first")


def ocr_path(work, stem, n):
    return os.path.join(work, "ocr", f"{stem}-{n:02d}.json")


# ---------------------------------------------------------------- render

def stage_render(args):
    from pptx import Presentation

    files = pptx_files(args.src, args.only)
    pdf_dir = os.path.join(args.work, "pdf")
    png_dir = os.path.join(args.work, "png")
    shown_dir = os.path.join(args.work, "shown")
    os.makedirs(pdf_dir, exist_ok=True)
    os.makedirs(png_dir, exist_ok=True)
    os.makedirs(shown_dir, exist_ok=True)
    if shutil.which("soffice") is None:
        die("soffice (LibreOffice) is required for the render stage")
    if shutil.which("pdftoppm") is None:
        die("pdftoppm (poppler-utils) is required for the render stage")

    # LibreOffice leaves hidden slides out of PDF exports. Render a copy in which every slide is
    # shown. The slide order is unchanged, so PNG n is still slide n. The source file is not touched.
    to_convert = []
    for path in files:
        prs = Presentation(path)
        hidden = []
        for i, slide in enumerate(prs.slides, 1):
            if slide._element.get("show") == "0":
                del slide._element.attrib["show"]
                hidden.append(i)
        copy = os.path.join(shown_dir, os.path.basename(path))
        if hidden:
            prs.save(copy)
            print(f"note {stem_of(path)}: slides {hidden} are hidden in PowerPoint; rendered and kept",
                  flush=True)
        else:
            shutil.copyfile(path, copy)
        to_convert.append(copy)

    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", pdf_dir, *to_convert],
                   check=True, timeout=1800, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for path in files:
        stem = stem_of(path)
        pdf = os.path.join(pdf_dir, stem + ".pdf")
        subprocess.run(["pdftoppm", "-png", "-scale-to-x", str(RENDER_W), "-scale-to-y", str(RENDER_H),
                        pdf, os.path.join(png_dir, stem)], check=True)
        expected = len(Presentation(path).slides)
        rendered = len(glob.glob(os.path.join(png_dir, f"{stem}-*.png")))
        status = "ok" if rendered == expected else f"MISMATCH (pptx has {expected})"
        print(f"rendered {stem}: {rendered} PNG, {status}", flush=True)


# ---------------------------------------------------------------- ocr

def stage_ocr(args):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        die("install the OCR engine: pip install rapidocr_onnxruntime")
    ocr_dir = os.path.join(args.work, "ocr")
    os.makedirs(ocr_dir, exist_ok=True)
    wanted = set(args.only or [])
    engine = RapidOCR()
    for png in sorted(glob.glob(os.path.join(args.work, "png", "*.png"))):
        stem = re.sub(r"-\d+\.png$", "", os.path.basename(png))
        n = page_number(png)
        if wanted and stem not in wanted:
            continue
        out = ocr_path(args.work, stem, n)
        if os.path.exists(out) and not args.force:
            continue
        result, _ = engine(png)
        boxes = []
        for box, text, conf in (result or []):
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            boxes.append({"x0": float(min(xs)), "y0": float(min(ys)),
                          "x1": float(max(xs)), "y1": float(max(ys)),
                          "text": text, "conf": float(conf)})
        with open(out, "w", encoding="utf-8") as f:
            json.dump(boxes, f, ensure_ascii=False)
        print(f"ocr {stem} {n:02d}: {len(boxes)} boxes", flush=True)


# ---------------------------------------------------------------- build helpers

def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def clean(text):
    text = text.replace("\u00b7", " ")   # middle dot used as a bullet by OCR
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\bAl\b", "AI", text)
    text = re.sub(r"\b(AwS|Aws|aws)\b", "AWS", text)
    return text


def esc(text):
    text = text.replace("\\", "\\\\")
    for ch in "*_[]<`":
        text = text.replace(ch, "\\" + ch)
    return text


def fix_text(text, corrections):
    text = re.sub(r"\s+", " ", text.replace("\u00b7", " ")).strip()
    for wrong, right in corrections.items():
        text = re.sub(r"(?<![A-Za-z])" + re.escape(wrong) + r"(?![A-Za-z])", right, text)
    text = re.sub(r"(?<=[a-z])Al(?![a-z])", "AI", text)   # GenAl, ResponsibleAl
    text = re.sub(r"\bAl\b", "AI", text)
    text = re.sub(r"\bAwS\b|\bAws\b|\baws\b", "AWS", text)
    return text


def load_boxes(work, stem, n):
    with open(ocr_path(work, stem, n), encoding="utf-8") as f:
        boxes = json.load(f)
    for b in boxes:
        b["h"] = max(1.0, b["y1"] - b["y0"])
        b["yc"] = (b["y0"] + b["y1"]) / 2
    return boxes


def pptx_title(slide):
    t = slide.shapes.title
    if t is not None and t.has_text_frame and t.text_frame.text.strip():
        return re.sub(r"\s+", " ", t.text_frame.text).strip()
    return None


def is_logo(b):
    return b["text"].strip().lower() == "aws" and (b["y0"] < 130 or b["y0"] > FOOTER_TOP)


def ocr_title_boxes(boxes):
    """Large text on slides without a title placeholder (section and cover slides)."""
    cands = [b for b in boxes if not is_logo(b) and b["y0"] < FOOTER_TOP]
    if not cands:
        return []
    big = max(b["h"] for b in cands)
    return [b for b in cands if b["h"] >= 0.85 * big]


def drop_noise(boxes, title, title_ids):
    keep = []
    tn = norm(title) if title else ""
    for b in boxes:
        if b["y0"] > FOOTER_TOP or is_logo(b) or id(b) in title_ids:
            continue
        if b["y0"] < TITLE_BAND and tn and norm(b["text"]) and norm(b["text"]) in tn:
            continue
        keep.append(b)
    return keep


def rows(boxes):
    """Group boxes into visual rows by vertical center."""
    out = []
    for b in sorted(boxes, key=lambda b: b["yc"]):
        for r in out:
            if abs(b["yc"] - r["yc"]) <= ROW_TOL * max(b["h"], r["h"]):
                r["boxes"].append(b)
                r["yc"] = sum(x["yc"] for x in r["boxes"]) / len(r["boxes"])
                r["h"] = max(r["h"], b["h"])
                break
        else:
            out.append({"boxes": [b], "yc": b["yc"], "h": b["h"]})
    return out


def segments(boxes, corrections):
    """Split each visual row into cells at large horizontal gaps; join words in a cell."""
    segs = []
    for r in rows(boxes):
        bs = sorted(r["boxes"], key=lambda b: b["x0"])
        cell = [bs[0]]
        for prev, cur in zip(bs, bs[1:]):
            if cur["x0"] - prev["x1"] > CELL_GAP:
                segs.append(cell)
                cell = [cur]
            else:
                cell.append(cur)
        segs.append(cell)
    out = []
    for cell in segs:
        out.append({
            "x0": min(b["x0"] for b in cell),
            "x1": max(b["x1"] for b in cell),
            "y0": min(b["y0"] for b in cell),
            "y1": max(b["y1"] for b in cell),
            "text": clean(" ".join(b["text"] for b in sorted(cell, key=lambda b: b["x0"]))),
        })
    return out


def paragraphs(segs):
    """Join segments of one paragraph or wrapped title: same column, close below."""
    items = []
    for s in sorted(segs, key=lambda s: (round(s["y0"] / ROW_BAND), s["x0"])):
        if not s["text"]:
            continue
        s_h = s["y1"] - s["y0"]
        s_xc = (s["x0"] + s["x1"]) / 2
        for it in reversed(items[-12:]):
            gap = s["y0"] - it["y1"]
            it_h = it["y1"] - it["y0"]
            if not (-10 <= gap <= MERGE_RATIO * min(s_h, it_h)):
                continue
            it_xc = (it["x0"] + it["x1"]) / 2
            if abs(s_xc - it_xc) <= 60 or abs(s["x0"] - it["x0"]) <= 20:
                it["text"] = f"{it['text']} {s['text']}"
                it["x0"] = min(it["x0"], s["x0"])
                it["x1"] = max(it["x1"], s["x1"])
                it["y1"] = max(it["y1"], s["y1"])
                break
        else:
            items.append(dict(s))
    return [i["text"] for i in items]


def content_lines(boxes, title, title_ids, ov):
    kept = drop_noise(boxes, title, title_ids)
    lines = [fix_text(t, ov.corrections) for t in paragraphs(segments(kept, ov.corrections))
             if t not in ov.icon_lines]
    tn = norm(title or "")
    seen, out = set(), []
    for t in lines:
        k = norm(t)
        if not k or k in seen:
            continue
        # Drop lines already present in the title; OCR often repeats it.
        if tn and (k == tn or (len(k) >= 4 and k in tn) or (len(tn) >= 6 and tn in k)):
            continue
        seen.add(k)
        out.append(t)
    return out


def parse_notes(slide):
    """Instructor lines start with '|' (e.g. '|- What: ...'). Student lines are plain text after a
    '|STUDENT NOTES' header, or any plain line before it. '|INSTRUCTOR NOTES' and '|STUDENT NOTES'
    lines are section headers, not bullets."""
    instr, student, anomalies = [], [], []
    if not slide.has_notes_slide:
        return instr, student, anomalies
    in_student = False
    for raw in slide.notes_slide.notes_text_frame.text.replace("\v", " ").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("|"):
            body = line[1:].strip()
            if re.match(r"^student notes\b", body, re.I):
                in_student = True
                continue
            if re.match(r"^instructor notes\b", body, re.I):
                in_student = False
                continue
            if in_student:
                anomalies.append(line)
            body = re.sub(r"^-\s*", "", body)
            m = re.match(r"^([^:]{1,40}):\s*(.+)$", body)
            if m:
                instr.append((m.group(1).strip(), m.group(2).strip()))
            elif body:
                instr.append((None, body))
        else:
            student.append(line)
    return instr, student, anomalies


def notes_block(instr, student):
    lines = []
    if instr:
        lines += ["**Instructor notes**", ""]
        for label, value in instr:
            lines.append(f"- **{esc(label)}:** {esc(value)}" if label else f"- {esc(value)}")
        lines.append("")
    if student:
        lines += ["**Student notes**", ""]
        lines += [f"- {esc(s)}" for s in student]
        lines.append("")
    return lines


def slide_text(stem, n, slide, boxes, ov):
    """Title, the source of the title, and the visible content of one slide. Shared by build and review."""
    title_ids = frozenset()
    title = pptx_title(slide)
    source = "pptx"
    if not title:
        tb = ocr_title_boxes(boxes)
        title_ids = frozenset(id(b) for b in tb)
        title = clean(" ".join(s["text"] for s in segments(tb, ov.corrections))) if tb else None
        source = "ocr"
    if (stem, n) in ov.titles:
        title = ov.titles[(stem, n)]
        source = "override"
    if not title:
        title = f"Slide {n}"
        source = "default"
    if (stem, n) in ov.content:
        content = ov.content[(stem, n)]
    else:
        content = content_lines(boxes, title, title_ids, ov)
    return title, source, content


JOINED_RE = re.compile(r"[A-Za-z]{16,}")   # OCR merged several words into one token


def stage_review(args):
    """Quality pass after check. Lists the slides whose text should be compared with the PNG.
    It does not fail: the list is the to-do for overrides."""
    from pptx import Presentation

    ov = Overrides(args.overrides)
    flagged = []
    for path in pptx_files(args.src, args.only):
        stem = stem_of(path)
        for n, slide in enumerate(Presentation(path).slides, 1):
            boxes = load_boxes(args.work, stem, n)
            title, source, content = slide_text(stem, n, slide, boxes, ov)
            reasons = []
            if source == "ocr":
                reasons.append("title from OCR")
                if len(title) < 4 or not re.search(r"[A-Za-z]{3}", title):
                    reasons.append("title unreadable")
                if len(title) > 70:
                    reasons.append("title too long, boxes probably merged")
                if JOINED_RE.search(title):
                    reasons.append("joined words in title")
            if (stem, n) not in ov.content:
                if any(JOINED_RE.search(c) for c in content):
                    reasons.append("joined words in content")
                confs = [b["conf"] for b in boxes if b["y0"] < FOOTER_TOP]
                if confs and sum(confs) / len(confs) < 0.85:
                    reasons.append(f"low OCR confidence {sum(confs) / len(confs):.2f}")
            if reasons:
                flagged.append((stem, n, title, reasons))
    for stem, n, title, reasons in flagged:
        print(f"{stem} slide {n:02d} {title!r}: {'; '.join(reasons)}")
    print(f"review: {len(flagged)} slide(s) to compare with the PNG; add overrides, then rebuild")


def build_deck(path, args, ov):
    from pptx import Presentation

    stem = stem_of(path)
    prefix = stem[:3].lower()
    slides = list(Presentation(path).slides)
    deck_dir = os.path.join(args.out, stem)
    img_dir = os.path.join(deck_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    blocks, deck_title, fallback, hidden = [], None, [], []
    for n, slide in enumerate(slides, 1):
        boxes = load_boxes(args.work, stem, n)
        if slide._element.get("show") == "0":
            hidden.append(n)
        title, source, content = slide_text(stem, n, slide, boxes, ov)
        if source == "ocr":
            fallback.append((n, title))
        if deck_title is None:
            deck_title = title
        instr, student, _ = parse_notes(slide)

        # The screenshot is the slide. Title and bullets go into a Details block, which the
        # live presentation hides and the details export shows beside the slide.
        lines = [f"[](.fullscreen-image#{prefix}-{n:02d})", "",
                 f"![{esc(title)} (slide {n})](images/{stem}_{n:02d}.png)", ""]
        details = [f"**{esc(title)}**", ""]
        if content:
            details += [f"- {esc(c)}" for c in content] + [""]
        lines += ["::: Details", ""] + details + [":::", ""]
        nb = notes_block(instr, student)
        if nb:
            lines += ["::: Notes", ""] + nb + [":::", ""]
        blocks.append("\n".join(lines))

        shutil.copyfile(png_path(args.work, stem, n), os.path.join(img_dir, f"{stem}_{n:02d}.png"))

    config = {
        "title": deck_title,
        "content": "README.md",
        "styles": ["cover.css"],
        "aspectRatio": "16/9",
        "plugins": {"preprocessors": ["header"], "processors": []},
    }
    with open(os.path.join(deck_dir, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(blocks).rstrip() + "\n")
    with open(os.path.join(deck_dir, "cover.css"), "w", encoding="utf-8") as f:
        f.write(COVER_CSS)
    with open(os.path.join(deck_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"built {stem}: {len(slides)} slides", flush=True)
    if hidden:
        print(f"  hidden in PowerPoint, included: slides {hidden} (remove them from the .pptx to drop them)")
    for n, title in fallback:
        print(f"  title from OCR, slide {n}: {title!r} (add a titles override if wrong)")


def stage_build(args):
    ov = Overrides(args.overrides)
    for path in pptx_files(args.src, args.only):
        build_deck(path, args, ov)


# ---------------------------------------------------------------- check

def stage_check(args):
    from pptx import Presentation
    from PIL import Image

    failed = []
    for path in pptx_files(args.src, args.only):
        stem = stem_of(path)
        deck = os.path.join(args.out, stem)
        n_slides = len(Presentation(path).slides)
        with open(os.path.join(deck, "README.md"), encoding="utf-8") as f:
            md = f.read()
        with open(os.path.join(deck, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        markers = re.findall(r"^\[\]\(\.fullscreen-image#[a-z0-9]+-(\d\d)\)$", md, re.M)
        images = re.findall(r"^!\[.*?\]\((images/[^)]+)\)$", md, re.M)
        details = md.count("::: Details")
        notes = md.count("::: Notes")
        closers = len(re.findall(r"^:::$", md, re.M))
        problems = []
        if len(markers) != n_slides:
            problems.append(f"{len(markers)} slide markers for {n_slides} slides")
        if [int(m) for m in markers] != list(range(1, len(markers) + 1)):
            problems.append("slide markers are not numbered 1..N in order")
        if len(images) != n_slides or details != n_slides:
            problems.append(f"images={len(images)} details={details}, expected {n_slides}")
        if closers != details + notes:
            problems.append("unbalanced ::: blocks")
        if re.search(r"^#{1,6} ", md, re.M):
            problems.append("heading found; headings would start extra slides with the header plugin")
        if "bgurl" in md:
            problems.append("bgurl found; the full-screen slides use an embedded image instead")
        if cfg.get("styles") != ["cover.css"]:
            problems.append("config.json must list cover.css in styles")
        for rel in images:
            full = os.path.join(deck, rel)
            if not os.path.exists(full):
                problems.append(f"missing {rel}")
            elif Image.open(full).size != (RENDER_W, RENDER_H):
                problems.append(f"{rel} is not {RENDER_W}x{RENDER_H}")
        for leftover in ["\v", "End of slide", "Long Description", "STUDENT NOTES", "|-"]:
            if leftover in md:
                problems.append(f"leftover text: {leftover!r}")
        status = "ok" if not problems else "FAILED"
        print(f"{stem}: {n_slides} slides, {notes} notes blocks, {status}")
        for p in problems:
            print(f"  - {p}")
        if problems:
            failed.append(stem)
    if failed:
        die(f"{len(failed)} deck(s) failed the check: {', '.join(failed)}")


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["all", "render", "ocr", "build", "check", "review"])
    parser.add_argument("--src", help="folder with the .pptx files")
    parser.add_argument("--work", help="scratch folder for PDFs, PNGs and OCR JSON")
    parser.add_argument("--out", help="folder that receives one deck folder per .pptx")
    parser.add_argument("--overrides", help="JSON file with manual corrections (see examples/)")
    parser.add_argument("--only", nargs="*", default=None, help="deck stems to process")
    parser.add_argument("--force", action="store_true", help="re-run OCR even when JSON exists")
    args = parser.parse_args()

    needed = {"all": ["src", "work", "out"], "render": ["src", "work"], "ocr": ["work"],
              "build": ["src", "work", "out"], "check": ["src", "out"], "review": ["src", "work"]}[args.stage]
    for key in needed:
        if not getattr(args, key):
            die(f"--{key} is required for '{args.stage}'")

    if args.stage in ("all", "render"):
        stage_render(args)
    if args.stage in ("all", "ocr"):
        stage_ocr(args)
    if args.stage in ("all", "build"):
        stage_build(args)
    if args.stage in ("all", "check"):
        stage_check(args)
    if args.stage in ("all", "review"):
        stage_review(args)


if __name__ == "__main__":
    main()
