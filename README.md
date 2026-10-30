# Joint Restraint Counter

Reads the utility department's **Restrained Joint Table** from a civil plan set PDF, finds the
fitting callouts on the utility sheets, and counts joint restraints for each utility line and pipe size.
It runs as a single Windows `.exe`: nothing to install, and nothing leaves your computer.

## Using it

1. Double-click `JointRestraintCounter.exe`. A small console window opens and your browser shows the app.
   Keep the console open while you work and close it when you're done.
2. Drop the plan set PDF on the page.
3. **Step 1, Restrained joint table:** the tool searches every sheet for the utility department's
   restrained joint table (usually on a details sheet) and reads it into a grid (minimum restrained
   length in feet, by fitting and pipe size), next to a picture of the table from the plans.
   PVC and DIP tables are kept separate. A banner says exactly where the lengths came from, e.g.
   *"PVC table: read from the plans, sheet C-9.0 (PDF page 5). Used for: Water main, Force main."*
   * Any cell you change is highlighted yellow (hover to see what the plans say), and the change is
     listed in the banner, the Excel file, the summary sheet and on the table in the marked-up plans.
   * A table added by hand is labeled **entered by hand, not read from the plans** everywhere.
   * If no table was found, the banner says so in red. Type the details sheet's PDF page number and
     click **Re-read table**.
4. **Step 2, Fittings:** every fitting callout found on the utility sheets (bends, vertical bends,
   tees, crosses, valves, tapping sleeves & valves, plugs/caps/dead ends, reducers), with its sheet,
   station, line (water / force main / reclaimed / fire), size and quantity. Click a row to see the
   callout boxed on the sheet. Uncheck anything that shouldn't count, fix anything misread, or add
   fittings it missed.
   These are left unchecked automatically, with a note saying why:
   * **duplicates:** the same fitting, size and station on the same alignment anywhere in the set
     (plan and profile, match lines, enlarged plans, overall utility plans). A plan horizontal bend
     and a profile vertical bend at the same station count as one bend.
   * **possible duplicates:** the same callout with no station repeated on one sheet. Check it back on
     if it really is a second fitting.
   * existing / removed fittings, service lines under 3", hydrant assemblies, callouts with no size
   Each fitting has an **Alignment** (defaults to its line type). If a plan set has two water main
   alignments that both start at 10+00, give them different names (e.g. WM-A, WM-B) so their stations
   aren't mixed together.
5. **Step 3, Quantities:** choose which table and pipe length (20 ft PVC, 18 ft DIP by default) each
   line uses, then **Download Excel** and/or **Download marked-up plans**. **Save count** saves your
   edits to a file you can open again later.

## Marked-up plans

**Download marked-up plans** gives you the whole plan set back, marked so it reads at a glance:

* **Restrained pipe highlighted in yellow** along the utility lines (colour-coded plans), with a
  **red tick where restraint stops** and a small dot at each fitting. Each fitting from the structure
  schedules is found on the drawing by following its callout tag ([FM-11], [W-129]) and leader to
  the pipe; its restrained length runs along that pipe around curves and bends, but not up hydrant or
  service laterals. Overlapping lengths merge into one band. The scale is measured from the fittings'
  stations and snapped to a standard scale (e.g. 1" = 40'); you can type it in step 3 instead.
* **A RESTRAINT column beside every structure schedule**: `2 MJ · 23'` (fitting joint restraints and
  the restrained length each way) for counted fittings, orange `!` when something needs a check, gray
  `- dup` / `- hydrant` / `- service` for entries that aren't counted. Hover a cell (or open it in the
  Bluebeam Markups List) for the full detail.
* **A small totals box on each sheet**, placed in an empty area: per line, fittings, MJ restraints,
  pipe joints and LF of restrained pipe on that sheet, with a key.
* **The restraint table** on the details sheet boxed in green with the lines it was used for (orange
  if cells were changed in the tool).
* **A summary sheet in front** with the quantities, where the table came from, the double counts
  removed and the settings; bookmarks to every marked sheet.

On plans with real text (no schedules), each fitting callout gets a compact label instead
(`#7 3 MJ · 47'`, blue counted / orange check / gray not counted).

The markups are real PDF annotations (author *Joint Restraint Counter*), so in Bluebeam they show in
the **Markups List** and can be moved, hidden, filtered or exported. Rotated sheets are handled.

## Plans with CAD text plotted as linework

Many plan sets (AutoCAD SHX fonts) have no real text in the PDF: every letter is drawn with lines.
The tool reads those with OCR (Tesseract, bundled in the exe):

* It finds **table grids** on every sheet and reads their titles, keeping the **restrained joint
  table** (e.g. SJCUD G-4) and the utility **structure schedules** (FORCEMAIN / WATER / REUSE
  STRUCTURE SCHEDULE: NO., TYPE, STATION, OFFSET, SIDE).
* Tables are read cell by cell. Size-by-size grids (tees: run x branch, reducers: large x small)
  and the notes under the table ("25' min. each run side of tees", "25' min. on small side" of
  reducers) are picked up. Each number column is checked to rise or fall steadily with pipe size;
  a cell that doesn't fit is re-read or flagged.
* Each schedule row becomes a fitting with its station and line, from the schedule's title.
  Stations OCR'd wrong in common ways ('84449.2', '794+25.2') are repaired and flagged orange.
  The same schedule entry on two sheets (match lines) counts once. Air release valves, hydrants
  (their tee, bend and valve are listed separately) and services under 3" aren't counted.
* Leader callouts on the plan drawn as linework are not read; the schedules list the same fittings.

The first read of a plan set takes a few minutes (about 2-3 for 90 sheets); opening the same file
again uses the saved results and takes seconds.

## How restraints are counted

For each fitting, with **L** = restrained length from the table and **J** = pipe length:

| Fitting | Restrained legs | Fitting (MJ) joint restraints |
|---|---|---|
| Bend (horizontal or vertical) | 2 legs x L | 2 |
| Tee | branch: 1 leg x L(branch); run: 2 legs x L(run) if the table has run lengths | 3 |
| Cross | 2 branch legs | 4 |
| Valve | 2 legs x L (uses the dead-end value if there's no valve column) | 2 |
| Tapping sleeve & valve | 1 leg on the new side | 1 |
| Plug / cap / dead end | 1 leg x L | 1 |
| Reducer | large side: 1 leg x L; small side: 1 leg if the table gives one (e.g. 25' min. note) | 2 (one each size) |

Pipe joint (bell) restraints per leg:
* **Conservative** (default): `ceil(L / J)`. This also covers cut pieces next to the fitting.
* **Strict:** `ceil(L / J) - 1`, counting only the bells closer than L to the fitting.

Vertical bends use the vertical-bend column if the table has one, otherwise the horizontal value.

### Overlapping restrained lengths (no double counting)

With **Net out overlapping restrained lengths** on (the default), each fitting's restrained zones are
laid out by station along its alignment. Each pipe joint is counted once, even where zones overlap:

* Zones are compared within the same line, alignment and **pipe size**, so a 6" hydrant lateral's
  valve isn't merged with the 16" main it tees off.
* Between two fittings **D** ft apart, restrained **F** ft from one and **B** ft from the other:
  `pipe joints = min(joints(F) + joints(B), joints(D))`
* Fittings at the same station (e.g. valve + plug) share one point, and the longest zone each way governs.
  An offset pair called out together ("(2) 8" 45° BENDS") is treated the same way; the short piece between
  the bends is held by the fittings' own MJ restraints.
* Tee branches, and fittings on a reducing tee's branch ("8"x6" TEE W/ 6" GV"), run off the main's
  alignment and are counted on their own.
* Plugs, caps and tapping valves restrain toward the rest of the line. A reducer restrains toward its
  large-size side.
* Fittings with no station can't be placed, so they're counted on their own; the results say how many.
  Type a station in step 2 to include them.

The results show every overlap that was netted out, and the Excel file has an **Overlaps** sheet.
Fitting (MJ) restraints aren't affected; every fitting joint gets one.

## Limits

* The PDF needs real text. If the CAD text was plotted as linework (SHX fonts), the tool says which
  pages it can't read; enter those fittings by hand, or re-plot with text as text.
* Table layouts vary a lot by utility. Simple rows-by-size tables, gridded or not, with one- or two-line
  headers, read well. Run x branch tee matrices and formula tables (`L = 144 - 4.93 x Lu`) need hand entry.

## Building the exe

* **GitHub:** push this folder to a GitHub repo. The workflow in `.github/workflows/build-exe.yml`
  builds the exe on Windows, checks it against `tests/sample_plans.pdf`, and publishes it on the
  repo's **Releases** page.
* **Any Windows PC with Python 3.11/3.12:** run `build_exe.bat`. The result is `dist\JointRestraintCounter.exe`.

Run from source: `pip install -r requirements.txt` then `python run_app.py`.
Self-test: `python tests/check_sample.py`.
