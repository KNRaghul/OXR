# Prompt: OXR settings sweep vs tuned PaddleOCR

Paste everything below the line into a fresh Claude Code session started in
`/home/whirldata/Documents/Personal/Vul_orch/ocr/OXR`.

---

## Role and goal

You are running a controlled OCR benchmark. Find out whether **any combination of
SoMark OXR settings** closes the gap to **tuned PaddleOCR** on the 25-file test set, and
report *which setting did what*, not just which run won.

The starting point is fixed: OXR at default settings matched **42/211** reference fields
exactly (19.9%), tuned PaddleOCR **134/211** (63.5%) — see `OXR_OCR_Test_Report.docx`.
PaddleOCR was already tuned with `~/Downloads/PaddleOCR/run_ocr_benchmark.py`
(17 recipes × det/rec models × thresholds); **do not re-tune or re-run PaddleOCR**. It is
the fixed baseline.

## Ground rules (non-negotiable)

1. **Reproduce before you measure.** Before scoring any new OXR run, the scorer must
   reproduce the published PaddleOCR results: all 162 exact/normalised/no-space booleans in
   `_field_accuracy.json` with **zero mismatches**, and the 3 Dec OXR default numbers
   (forms 30/54, screenshots 9/53, Arabic 3/104) from `output/raw/`. If either fails, stop
   and report the mismatch. Do not proceed on a scorer you have not validated.
2. **One scorer, both engines.** Same normalisation, same best-matching-span character
   accuracy, same exclusions (`uncertain`, `cell_split`) for OXR and PaddleOCR.
3. **No hand-typed numbers.** Every figure in the report is regenerated from `runs.jsonl`
   by a script. If a number cannot be regenerated, it does not go in the report.
4. **Do not edit `src/invoice_reader/`.** It is shared code. The harness calls the OXR API
   directly with its own `httpx` client.
5. **Data.** The free API stores image crops at public URLs. Upload **only** the 25 files
   listed below — the user approved exactly these. Mask SSN/EIN digits in every output.
6. **Resumable and append-only.** Run id = sha256(file bytes + canonical JSON of the
   config). Append one JSON line per call to `bench/runs/runs.jsonl` and save the raw
   response next to it. Re-running a command must skip completed ids.
7. **Be polite to the free API.** One request at a time. Retry 3× with 2/4/8 s backoff.
   If more than 20% of calls in a stage fail, stop that stage and report.
8. **Separate the three "no change" cases.** For every setting, say which applies:
   *ignored by the server* (output byte-identical to default), *no effect* (output differs
   but score within the noise band), or *real effect* (score outside the noise band).

## Inputs

| Set | Files | Path |
|---|---|---|
| Form PDFs | 10 | `~/Downloads/PaddleOCR/New Client Invoices/Re_ Rogelio de Jesus Morales shared _VM Processes-20260617_070225-Meeting Recording_ with you/*.pdf` |
| Screenshots / scans of the same forms | 13 | `~/Downloads/PaddleOCR/New Client Invoices/temp screen shots/*.png` + `7CIHsf (Edited).png`, `TtSRht (Edited).png` |
| Arabic invoices | 2 | `~/Downloads/PaddleOCR/Arabian Invoices/{arabian_invoice_1.png,difficult_arabic1.jpg}` |

**References and PaddleOCR baseline**

- Forms: `~/Downloads/PaddleOCR/ocr_extraction_results/_field_accuracy.json` (`rows`: pdf,
  field, truth, kind, uncertain, cell_split) and PaddleOCR text `<stem with ()[] → _>.txt`
  in the same folder.
- Screenshots: same references, mapped screenshot → source PDF (map and hidden fields in
  `bench/score_shots.py`); PaddleOCR text in
  `~/Downloads/PaddleOCR/ocr_screenshots/_screenshots_ocr.json` (`layout` field).
- Arabic: 104 references `INV1` (33) / `INV2` (71) in `bench/arabic_refs.py`, with
  `norm()` mapping Arabic-Indic digits and removing spaces. PaddleOCR Arabic raw output no
  longer exists — use the published per-field results (75/104) as a fixed baseline.
- Template text: `anchor_recall(text, doc_type)` from
  `~/Downloads/PaddleOCR/ocrbench_metrics.py` (82% fuzzy threshold).

## What can be varied

**Server settings** (multipart form fields on `POST {SOMARK_BASE_URL}/parse/sync`; each
object is JSON-encoded in one field):

| Field | Setting | Levels to test | Hypothesis |
|---|---|---|---|
| `feature_config` | `keep_header_footer` | false (default), true | Recovers revision lines, `Cat. No.` |
| `extra` | `temperature` | default, 0, 0.3, 0.7 | 0 reduces invented text |
| `extra` | `top_p` | default, 0.5, 0.9 | Lower reduces invented text |
| `extra` | `repetition_penalty` | default, 1.05, 1.1, 1.2 | Stops the 4 repetition loops |
| `element_formats` | `table` | html (default), markdown | Changes table text layout |
| `element_formats` | `image` | url (default), base64, none | Probe only; may stop public crop hosting |

**Input variants** (client-side, no server setting):

| Variant | Applies to | Hypothesis |
|---|---|---|
| PDF as uploaded (default) | 10 PDFs | — |
| Embedded raster extracted at native pixels (PNG) | 10 PDFs | These PDFs are a single 96-DPI JPEG; avoids server re-render |
| ×2 Lanczos upscale | all images | Small print and handwriting (helped PaddleOCR) |
| Picture-region recovery: crop every `Picture` block by its bbox, send each crop back to OXR, splice text in place | all | Targets the largest loss (82 of 102 OXR misses were text never emitted) |

## Metrics (per run, per file, then per group)

- Fields exact (no-space match) and mean character accuracy — forms, screenshots, Arabic
  (and Arabic by category: Arabic words / Latin & Western digits / Arabic-Indic digits).
- Forms split: typed vs handwritten; handwritten with digits vs letters only.
- Template anchor recall (forms only).
- Failure flags: **picture-only** (Markdown is only image links or <50 chars of text),
  **repetition loop** (`(.{1,20})\1{8,}`), **missing region** (Picture blocks emitted
  as image only), API error.
- Near-miss / invention signal: fields with char accuracy ≥ 0.8 but not exact.
- Server time (`metadata.processing_time_ms`) and end-to-end time.

## Protocol — staged, not a full grid

A full factorial is ~288 configs × 25 files ≈ 7,200 calls (10–58 h on the free API). Do
not run it. Spend each stage's budget where the previous stage showed an effect.

**Stage 0 — Probe and noise (~45 calls).**
(a) Re-run the default config on all 25 files once. The per-group difference from the
3 Dec output is the **noise band**; also note whether output is byte-identical (is the
server deterministic?).
(b) On `W9 (Manual - Bad)[21].pdf` and `difficult_arabic1.jpg`, run default ×2 more and
each setting at an extreme (`keep_header_footer=true`, `table=markdown`, `image=none`,
`temperature=1.5`, `top_p=0.3`, `repetition_penalty=1.3`). A setting whose output is
byte-identical to default on both files is **ignored** — drop it from later stages and
say so in the report.

**Stage 1 — One factor at a time (≤ ~330 calls).** For every setting that is not ignored,
run each level in the table on all 25 files with everything else at default. Run the
input variants the same way. Score each against default. A level is a **winner** if it
gains more than the noise band (and at least +2 exact fields) on forms, screenshots or
Arabic, without losing more than 1 exact field in any other group.

**Stage 2 — Combine winners (≤ 12 configs × 25 = 300 calls).** Full factorial over only
the settings that produced a winner: their best one or two levels plus default. If more
than 12 combinations would result, keep the strongest three settings and say which were
cut.

**Stage 3 — Confirm (~50 calls).** Run the best Stage 2 config twice more on all 25. Report
the mean and the spread. Only call it better than default if the improvement holds on all
three runs.

## Deliverables

1. `bench/` — harness, scorers and `runs/runs.jsonl` (raw responses kept).
2. `OXR_Settings_Sweep_Report.docx` in the repo root, structured as:
   - **Summary** (5–7 bullets): best OXR config vs OXR default vs tuned PaddleOCR in one
     line each; whether any setting closes the gap; what to change in the pipeline.
   - **Settings table**: every setting × level → ignored / no effect / effect, with
     Δ exact fields per group and Δ char accuracy.
   - **Combination table**: every Stage 2 config, all metrics, sorted by total exact.
   - **Best config vs default vs PaddleOCR**: same group tables as the 3 Dec report.
   - **Failure flags before/after**: picture-only, loops, missing regions, per file.
   - **Fields that changed**: every field whose exact flag flipped, old → new value.
   - **Method and caveats**: noise band, sample size (211 fields, 2 invoices), data
     handling, anything skipped and why.
3. Keep `OXR_OCR_Test_Report.docx` unchanged.

## Stop and ask the user if

- the scorer does not reproduce the published numbers (rule 1);
- the API is down or rate-limits for more than 15 minutes;
- every server setting turns out to be ignored (the sweep then reduces to input variants
  — confirm before continuing);
- a stage would exceed its call budget above.

Do not commit, push or stage anything in git.
