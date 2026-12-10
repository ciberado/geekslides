---
name: pptx-to-geekslides
description: 'Convert PowerPoint (.pptx) decks into GeekSlides decks where each slide is a full-screen screenshot, with its visible text and speaker notes in Details and Notes blocks. Use when: importing or converting .pptx files into GeekSlides, rendering PowerPoint slides to PNG, extracting instructor or student notes from PowerPoint, serving a folder of decks for live presentation with sync rooms, or debugging full-screen slide images and Details blocks.'
argument-hint: 'Folder with the .pptx files, a scratch folder, and the folder for the generated decks'
---

# PPTX to GeekSlides

Turns each `.pptx` into one GeekSlides deck folder. Every slide shows its PowerPoint rendering as
a full-screen image. The slide title, the visible text and the notes live in a `::: Details`
block and a `::: Notes` block, so the presenter sees only the image.

Use `scripts/pptx_to_deck.py`. Do not rebuild the pipeline by hand.

## When to use

- Converting a set of PowerPoint decks (for example, instructor decks) into GeekSlides.
- Re-running the conversion after editing a `.pptx`, or after changing the manual overrides.
- Debugging a generated deck: missing notes, wrong titles, garbled visible text.
- Serving the generated decks from one local server with one sync room per deck.

Do not use this skill for Hub PPTX import (`how-to/24-import-powerpoint.md`). The Hub converts
slides to HTML, while this skill produces a Markdown deck with one image per slide.

## Requirements

| Tool | Used for | Install |
|---|---|---|
| Python 3 with `python-pptx`, `Pillow`, `rapidocr_onnxruntime` | build, OCR, check | `pip install python-pptx pillow rapidocr_onnxruntime` |
| LibreOffice (`soffice`) | render `.pptx` to PDF | system package |
| `pdftoppm` and `pdfinfo` (poppler-utils) | PDF to PNG | system package |
| GeekSlides CLI | verify exports and serve decks | `npm ci` in this repository |

RapidOCR ships its models inside the wheel. It runs on CPU in about 2 seconds per slide.

## Procedure

### 1. Inventory the input

List the `.pptx` files and their slide counts. Confirm with the user:

- **Notes**: keep instructor notes, student notes, or both. The default is both (see Notes format).
- **Output folder**: the decks are written to `<out>/<deck>/`.
- **Overrides**: whether a JSON file with manual corrections already exists (see step 3).

### 2. Run the pipeline

```bash
python3 .github/skills/pptx-to-geekslides/scripts/pptx_to_deck.py all \
  --src <folder-with-pptx> \
  --work /tmp/pptx-work \
  --out <folder-for-decks> \
  --overrides <overrides.json>      # optional
  --only M04_InstructorDeck         # optional, one deck while iterating
```

Stages, in order. Rerun one stage with its own subcommand when only that stage changed.

| Stage | Input | Output |
|---|---|---|
| `render` | `.pptx` | `work/pdf/*.pdf`, `work/png/<deck>-NN.png` at 1920x1080 |
| `ocr` | PNG | `work/ocr/<deck>-NN.json` (text boxes with coordinates) |
| `build` | `.pptx` notes and titles, OCR boxes, overrides | `<out>/<deck>/README.md`, `config.json`, `cover.css`, `images/` |
| `check` | built decks | pass or fail per deck, with reasons |

`ocr` skips slides whose JSON already exists. Use `--force` to rerun it.

### 3. Review and correct the output

The visible text comes from OCR, so expect errors. Fix them in the overrides file, never by
editing the generated `README.md`, because the next build overwrites it.

- `corrections`: wrong to right, whole tokens. Use it for word joins such as
  `GenerativeAlEssentials` and for misreads such as `AwS`.
- `icon_lines`: OCR lines that are icon glyphs (for example `0OO`).
- `titles`: `{ "<deck>": { "<slide>": "Title" } }`. Use it when the title is missing or wrong.
- `content`: `{ "<deck>": { "<slide>": ["line", "..."] } }`. Replaces the OCR text of one slide.
  Use it for dense or garbled slides after reading the PNG.

`examples/aws-ai-practitioner.overrides.json` shows all four keys.

Look at the PNG of every slide whose OCR lines look wrong, such as quiz options, diagrams and
small-print pages. Transcribe the text into `content` from the image.

### 4. Check

The `check` stage validates each deck. It fails when:

- the number of slides differs from the `.pptx`;
- a slide marker or image is missing, or a marker is out of order;
- a `::: Details` or `::: Notes` block is not closed;
- a heading exists in the body (the header plugin would turn it into an extra slide);
- `bgurl` is used (full-screen slides use an embedded image instead);
- `config.json` does not list `cover.css` in `styles`;
- an image is not 1920x1080, or leftover control text remains in the Markdown.

### 4b. Review (quality pass)

`review` runs after `check`, and `all` runs it last. It lists the slides that need a look at the
PNG, with the reason for each. It never fails.

```bash
python3 .github/skills/pptx-to-geekslides/scripts/pptx_to_deck.py review \
  --src <folder-with-pptx> --work /tmp/pptx-work --overrides <overrides.json>
```

It flags a slide when:

- its title came from OCR (no title placeholder), and the title is unreadable, too long, or has
  joined words;
- its content has a token of 16 or more letters with no space (OCR merged words; some legitimate
  long words such as `Interpretability` are flagged too);
- the mean OCR confidence of the slide is below 0.85.

A slide that already has a `titles` or `content` override is not flagged. An override therefore
silences the flag. It does not prove the text is right. Compare the overridden text with the PNG
before treating it as done.

Fixing a flagged slide, in order of preference:

1. **Native text exists in the `.pptx`.** Read the text from the placeholders, text boxes and
   tables, which is exact. The v1 course decks work this way. Their titles come from the first
   text in the slide that is not a `Module N:` header and not a number. A slide with the
   `Module N:` header on top and the real title below (for example, "Module outline" under
   "Module 1: Introducing Generative AI") needs the next text instead.
2. **Text only inside a picture.** Open the PNG, transcribe the visible text into `content`, and
   keep the wording of the slide.
3. **Nothing readable.** Set `content` to an empty list. A slide with no visible text is
   better than garbled OCR text.

After editing the overrides, rebuild with the `build` stage and run `review` again. Stop when
the list is empty, and still spot-check a sample of PNGs by eye.

### 5. Verify the rendering

Check the output as a presenter sees it, not only as Markdown.

```bash
geekslides pdf --config <out>/<deck>/config.json --format slides --output /tmp/<deck>.pdf
geekslides pdf --config <out>/<deck>/config.json --format slides-notes --output /tmp/<deck>-notes.pdf
```

Then render a page with `pdftoppm` and read it. Expect the screenshot to fill the page, the
Details text to appear only in the `slides-details` export, and the notes to appear in
`slides-notes`. The PDF is an image, so `pdftotext` does not see the slide text.

### 6. Serve the decks and open rooms

`geekslides dev` only reads files from the folder that contains the `--config` file. A config
file in one deck folder therefore cannot serve another deck (the server answers HTTP 403). Put
a helper config in the decks folder and point the server at it:

```json
{
  "title": "GeekSlides decks",
  "content": "M00_InstructorDeck/README.md",
  "aspectRatio": "16/9"
}
```

Save it as `<out>/serve.json`, then run:

```bash
geekslides dev --config <out>/serve.json --port 5173 --ws-port 1234
```

Each deck opens with its own config path, and a sync room per deck:

```
http://localhost:5173/?config=<encoded config path>&room=m04
http://localhost:5173/?config=<encoded config path>&room=m04&view=speaker
```

The encoded config path is the absolute path to `<out>/<deck>/config.json` prefixed with
`/@fs`, URL-encoded (`quote(path, safe="")` in Python). The room name must be unique per deck.
Sync needs the `--ws-port` server, so do not pass `--no-sync`.

Sync was verified in one room: a second browser in the same room followed the presenter from
`m00-01` to `m00-03`.

## Output format

Each slide is four blocks: a slide marker, the image, Details, and optional Notes.

```markdown
[](.fullscreen-image#m04-05)

![A workflow you already run (slide 5)](images/M04_InstructorDeck_05.png)

::: Details

**A workflow you already run**

- Monday status update for your manager:
- Trigger

:::

::: Notes

**Instructor notes**

- **Timing:** 20 minutes

**Student notes**

- A workflow you already implement and might not think of as a workflow.

:::
```

`cover.css` is copied into every deck and listed in `styles`. Its only rule places the image
over the whole slide:

```css
section.content.fullscreen-image .block-image { position: absolute; inset: 0; margin: 0; }
section.content.fullscreen-image .block-image img { width: 100%; height: 100%; object-fit: cover; }
```

Why this design:

- **Embedded image, not `bgurl`.** The engine applies `bgurl` as an inline background. A CSS
  rule on an embedded image is easier to read and to change.
- **Details, not visible bullets.** The screenshot already shows the visible text. Details keep
  the text for the details export and the engine hides them in the live presentation
  (`.gs-details { display: none }` in `packages/engine/src/core/Slide.ts`).
- **Header plugin enabled, no headings in the body.** Titles are in Details, so the plugin
  never starts an extra slide.

## Notes format

The notes page can use either of two conventions. The parser accepts both.

Convention A (v3 course decks):

```
|- What: ...               instructor line, becomes "- **What:** ..."
|- Timing: 30 min          instructor line, becomes "- **Timing:** 30 min"
|STUDENT NOTES:            header, everything after it is student text
plain sentence               student text (before the header too)
```

Convention B (v1 course decks):

```
|INSTRUCTOR NOTES:         header, not a bullet
|Explain the learning process.   instructor line, becomes a bullet
|STUDENT NOTES            header, everything after it is student text
Plain paragraph text.        student text
```

Rules for both:

- Instructor lines go under `**Instructor notes**`, student lines under `**Student notes**`.
- A slide without notes gets no `::: Notes` block, and neither does a header with nothing after it.
- Notes that are only a URL are kept as student notes.
- Soft line breaks (`\v`) inside a note become a space. Otherwise the Markdown contains control
  characters and `check` fails.

## Hidden slides

LibreOffice leaves hidden slides out of PDF exports. The render stage therefore renders a copy in
which every slide is shown. The slide order is unchanged, so PNG `n` is still slide `n`, and the
source `.pptx` is not modified. Hidden slides are included in the deck, and `build` reports them.
Delete a hidden slide from the `.pptx` if it should not appear.

## Source of the visible text

The skill reads visible text from the OCR of the rendered PNG. That is the right source for decks
whose text sits inside full-slide pictures (the v3 course decks).

It is the wrong source for decks whose text is native (editable placeholders, text boxes and
tables). The v1 course decks are of this kind, and their OCR titles are often wrong or merged
("?", "1", "ldentifying", several sentences joined). The skill has no native-text mode yet.
Until it does, take the titles and content of such decks from the native text through overrides
(step 4b). The `review` stage finds the slides to fix.

## Visible text and hidden placeholders

- Most v3 slides keep their visible content in a full-slide picture. `python-pptx` cannot read
  it, which is why the visible text comes from OCR of the rendered PNG.
- Some slide layouts add accessibility placeholders with descriptions such as
  `Long Description: 108 words` or `End of slide`. They are not visible on the slide and the
  build ignores them. Verify one slide in the PNG before relying on this.
- Only the title placeholder is read from the `.pptx` for the title. Slides without one get the
  largest OCR text, excluding the AWS logo and the footer.

## Known limits

- **Diagrams and quiz slides.** Text may be split into fragments or come out in a different
  order. Option letters can be lost. Fix them with `content`.
- **Small print.** OCR joins words (`learncloudskills`) and misreads characters. The
  `corrections` list fixes the ones found so far. Scan the output for long lowercase tokens
  and check them against the PNG.
- **Upside-down or rotated text.** OCR returns garbage. Use `content`.
- **Title-only slides.** A slide whose only visible text is its title gets no bullets. The PNG
  is its only content.
- **Fonts.** LibreOffice may substitute fonts, so the PNG can differ slightly from PowerPoint.
- **Theme.** Decks use the default GeekSlides theme because no `styles` other than `cover.css`
  are set.

## Verified in this repository

With `examples/aws-ai-practitioner.overrides.json`, the nine AWS course decks (201 slides) were
rebuilt from scratch: render, OCR and build. `check` passed for every deck. The output is
byte-identical to the decks used for the course (`README.md`, `config.json`, `cover.css` and
every image).
