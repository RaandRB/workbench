# Workbench redesign proposal

Date: 2026-12-02. Reviewer: independent, read-only. Looked at: /, /#decisions, /?card=P2, a /doc/ page, mobile width, and board.py / style.css.

## 1. What is wrong now

**One page does five jobs.** The overview is about 2,500 px tall on desktop and holds: what waits, card map, audit, session launcher, work in flight, progress, pages, documents. Two tabs exist, but the second (Decisions) is mostly a flat list of 45 one-line "Decided" items. So the tab bar suggests a structure the page does not have.

**The order does not match the owner's questions.** The owner arrives asking, in this order:
1. Is anything running, and how far? (the pulse sits inside the first card, as a grey box among buttons)
2. What waits on me? (this is the first heading, good)
3. What did the audit find and what is fixed?
4. What does card X mean and what became of it?
5. Where is the doc / page for it?
6. Start the next session.

Today the answers are: 1 buried, 2 first, 3 below the fold, 4 only through a side panel, 5 at the very bottom, 6 mid-page.

**The same fact appears four times.** Stage 2 status shows in: the "What waits" card, the table of parts (left), the "Work in flight" row (build/audit buttons repeated), and "Progress" (checkbox list of the same parts, again). Audit findings show in the audit list, as orange badges on cards in the parts table, and in the panel. Docs show as chips, as buttons, and in a Documents list.

**The parts table fights the card map.** Both list cards by family. The table lists them by part (good: it is the build order). The map lists them by family (good: it is the meaning). Side by side they squeeze each other; the table's Cards column truncates ("A6 Marker conventions vs the...") at 1440 px. This is the main clutter.

**Navigation dead ends.**
- The card panel opens over the page, but a /doc/ page has no panel link back, no nav, no tabs. After reading a doc, the only way back is the browser button.
- Decisions tab cards are not linked to their trail (parts, findings, code). The panel has it; the tab does not.
- "Read the full finding" opens a dropdown, but the finding's code location, the cards it touches and its fix state are three separate pieces in three places.
- Tabs use hash links (#decisions), docs use paths, panel uses ?card=. Three schemes, no shared back behaviour.
- Pages (curves_and_surfaces.html etc.) and Documents are a flat dump at the bottom; the dated notes are in no order that means anything.

**Visual.** Everything is a white card on grey with the same weight. Bold elements: none. The green progress bars, red badges, orange circles, black "high" pills and teal buttons all compete. Type is one family at nearly one size. Small grey text is used for real content (the audit summaries, the pulse).

## 2. The idea: one spine, four views

The project already has a spine: **stage -> part -> card -> finding**. Make that the only structure. Every page is a view of the spine with the same header and the same ways to click.

Views (each has its own URL, each is a normal page, back button works):

| URL | Name | Question it answers |
|---|---|---|
| / | **Now** | What is running, what waits on me, what is next |
| /build | **Build** | Parts of the current stage, one row each, with audit and fixes under the part |
| /cards | **Cards** | The map and the decisions: by family, with state; one card opens in place |
| /library | **Library** | Docs and pages, grouped by workflow step, not by date |
| /doc/... | reading view | A doc, with the spine strip above it |

Delete: the tab bar (replaced by a left rail, below), the "Progress" section (it is the parts table again), the "Work in flight" section (it is one row of repeated buttons), the "Documents" and "Pages" lists at the bottom (move to Library), the "Start a session" block as a page-wide section (becomes a small drawer, see 4).

Keep: the card map as a pipeline (owner likes it; it becomes the Cards view's left column and a compact strip on Build), the audit list with gists and the dropdown (becomes the body of the Build view).

## 3. Navigation model

**A left rail, 150 px, on every page including /doc/.** Four items and a status dot:

```
 RandR
 stage2-risk
 ------------
 * Now        <- dot: green running / amber waiting on you / none idle
   Build   8/9
   Cards   45
   Library
 ------------
 [ Start ]  <- opens the session drawer
 branch, 26 dirty, last commit
```

The rail replaces the header block (branch, uncommitted, last commit move to its foot). That frees about 150 px of height on every page and gives the "more space" the owner wanted: the content column is then one wide column, no more two-column squeeze.

**Everything is a link to a URL, and the same click does the same thing everywhere.**

| Click | Goes to |
|---|---|
| A card chip (P2) anywhere | /cards?c=P2 : the card opens as a right-hand panel on top of the Cards view. On Cards itself it is in place. Same panel everywhere, deep-linkable, closes with Esc. |
| A part number (3) | /build#part-3 |
| A finding (H1, M3) | /build#H1 with its dropdown open |
| A doc chip (brief, build note) | /doc/... with the spine strip at the top (see below) |
| A family letter (P) | /cards#P |

**Spine strip on /doc/ pages.** A thin bar above the doc: `Stage 2 > Part 4 > cards P1 P2 P3 M2 > audit H1 M2 L2`. Each piece is a link. This fixes the dead end: from a brief you can jump to its cards, its audit, its build note. Also shows "this file: brief, approved".

**The panel gets a fixed anatomy** (it is good already; make it uniform): title and state, the choice in one line, "became" (code, tests), "part", "findings", "depends on / built on by", "open in Cards". No scrolling to find findings: findings go first when any are open.

**Back button works** because each view is its own URL and the panel is a query param (pushState, not hidden state).

## 4. Views and wireframes

Width: 1440. Rail 150, content max 1100, page padding 32.

### 4.1 Now (/)

The only page that must answer the first three questions without scrolling.

```
+------+---------------------------------------------------------------+
| rail | NOW                                                           |
|      | +-----------------------------------------------------------+ |
|      | | [########### BOLD BAND, one colour ###################]    | |
|      | | BUILD  part 8 of 9: backtest        step 5/7  started 14:12 | |
|      | | "Charts render on both page sizes, but only at reduced..."  | |
|      | | [Build note] [Audit now] [Continue: part 8 of 9]            | |
|      | +-----------------------------------------------------------+ |
|      |                                                               |
|      | WAITS ON YOU (3)                                              |
|      |  1  Approve the brief for stage 3          [Read] [Approve]   |
|      |  2  Pick fixes: 7 of 18 findings open       [Open in Build]   |
|      |  3  Card R4 recommendation ready           [Open card]        |
|      |                                                               |
|      | THIS STAGE                                                    |
|      | 1 2 3 4 5 6 7 [8] 9     <- 9 squares, colour = state          |
|      | audit after part 7: 1 high 5 med 4 low  7 fixed  -> Build     |
|      |                                                               |
|      | RECENT (5 lines): commit, note updated, card decided, ...     |
+------+---------------------------------------------------------------+
```

- The **bold band** is the one bold element (see 5). It always shows the live session: what it is (build/audit/fix), where it is (part, step n of m), the latest line it wrote, buttons. When nothing runs, the band is the "next action" instead, in the same place and shape.
- "Waits on you" is a numbered list of at most five items, each one action. Today's mix of explanatory prose goes into the item's link target.
- "This stage" is nine small squares. It is a summary, not a second table. It links to Build.
- Recent: replaces "Last commit ... 4 hours ago" and the pulse log. Five lines, newest first.

### 4.2 Build (/build)

One row per part, in build order. The parts table and the audit become one thing: findings sit under the part they belong to.

```
BUILD   Stage 2: quotes to a risk page            [stage v] [audit: after part 7]

 7  risk measures, contributions, sensitivities       DONE   audited
    cards  R2 R3 R8 R9 R11 ...   (chips, wrap, never truncate)
    note: build note 7 ->        brief statements 9 done
    FINDINGS  1 high  2 med  1 low  (all fixed except M4)
      H1  The barrier is worth more than...  fixed          [Read the full finding v]
      M4  The R3 evidence eyes on 99% VaR... to fix         [Read the full finding v]

 8  backtest                                          BUILDING  step 5/7
    cards  R4
    ...
 9  the risk page                                     not started
```

- Part row collapsed by default if done and clean; expanded if it has open findings or is running.
- Chips never truncate: show the id only; the title appears on hover and in the panel. Id plus a family colour is enough for this owner, who knows the ids.
- Findings: keep the gist plus dropdown exactly as now. Add one line per finding: "touches P2 S1" as chips, code path as a mono link. Severity is a left border colour, not a pill.
- Findings are listed once, here. The orange badges on cards in other places become a small number on the chip.
- A right-hand strip repeats the family pipeline compactly (letters only, 8 boxes in a column) so the map is always one glance away and shows which families the current part touches.

### 4.3 Cards (/cards)

```
CARDS   45 decided, 0 open                 filter: [all] [open] [has findings]

 +------ pipeline ------+ +-- cards of family S (selected) ----------------+
 |  A  Architecture   8  | |  S1  Smile model per expiry          d         |
 |  v                    | |      became: svi.py   part 2   1 finding       |
 |  C  Curves         8  | |  S2  Surface fit and shock coords    e         |
 |  v                    | |  ...                                           |
 |  S  Surfaces       6 <| |                                                |
 |  v                    | |                                                |
 |  M  Vol models     2  | |                                                |
 |  B  Book           1  | |                                                |
 |  P  Pricers        5  | |                                                |
 |  R  Scenarios/risk 11 | |                                                |
 +-----------------------+ +------------------------------------------------+
```

- Left: the pipeline the owner liked, sticky, clickable. It becomes the family navigation (the grouping the owner asked for, "like the architecture one").
- Right: all cards of the selected family, one line each with: id, title, choice (short), the part it was built in, finding count. Click a card: it expands in place into the panel anatomy (no overlay on this view).
- "Proposed questions" (open/draft cards with the Send flow) live here as a top section when any exist, with the progress bar and Send. When none are open, a single line says so. Today the toolbar shows "0 of 0 marked" with nothing to mark: hide it when empty.

### 4.4 Library (/library)

Group by the workflow, not date:

```
 DECIDE     decisions.md   universe.md
 DESIGN     designs/2026-12-01-stage2-risk
 BRIEF      briefs/...
 BUILD      builds/...     (part notes)
 AUDIT      audits/...
 SPEC       SPEC.md   README.md   CLAUDE.md
 NOTES      5 notes, one line each (title and first sentence)
 PAGES      curves and surfaces | book | market data | how it works   (with thumbnails)
```

One line each: title, age, status chip (approved / built / audited). No full path as the label; the path goes in a tooltip.

### 4.5 Session drawer

The "Start a session" block is 11 rows with inputs and hints and is permanent. Replace with a **[Start]** button in the rail that opens a drawer from the right (same slot as the card panel). Inside: the same rows. Context-first: put the one recommended next action at the top as a big button ("Continue: part 8 of 9"), the rest under "Other steps". Frame and Scope are rarely used once framed: collapse them under "Other steps".

## 5. Visual system

Keep the light, quiet look and the sans font. Make four decisions.

**Colour: five named colours, no more.**
- Ink (#14232b): text.
- Paper (#f4f6f6): page; Card (#ffffff): panels.
- Teal (#0d5666): action and "running". The only filled colour on the page (buttons and the bold band).
- Amber (#c27a10): waits on you / open finding.
- Green (#2f7d4f): done / fixed. Only used on small marks, never on big bars.
- Red is for "high" findings only, and only as a 3 px left border plus the id. Delete the red pills, orange circles and the green progress bars.

**Type roles (3):**
- Display: 28 px semibold, one per page (the page name).
- Body: 15 px, the owner reads the audit gists here, not at 12 px grey.
- Mono small: 12 px, for ids, paths, code locations. Ids always mono and bold, so P2 is recognisable anywhere.
Minimum size anywhere: 12 px. Grey text only for hints, never for content.

**One bold element: the live band on Now.** Full width, teal background, white text, 16 px, with a thin progress rule at its foot. It is the only thing filled with colour, so the eye lands on "what is running". On Build the running part row gets a teal left bar of the same colour, echoing it.

**Spacing:** fewer boxes. Use one 24 px vertical rhythm and a hairline rule between sections; drop the box-in-a-box nesting (card inside section inside card). Cards (white) only for the panel, the band and finding groups.

**Family colours:** none. The letter and position in the pipeline already carry family. Do not add a rainbow.

**Mobile (390):** rail becomes a bottom bar of four icons plus text; the panel and drawer become full-screen sheets; part rows stack. Today's mobile page is the desktop page in one column with a very long scroll; with Now being short this fixes most of it.

## 6. Buildability

All server-side, no build step.
- Add a `shell(view, body)` wrapper next to page(): rail + main. Each view is a function returning body HTML, reusing today's functions: `todo()`, `audit_html()`, `side_map()`/`card_map()`, `card_trails()`, `build_progress()`, `pulse_data()`, `part_cards()`, `part_state()`, `audit_findings()`. The data layer needs no change.
- Router: extend the do_GET path switch (around line 1715) with /build, /cards, /library. Keep / working. Redirect old /#decisions to /cards.
- Panel: keep the existing click-to-open code; change it so that it sets ?c= with history.pushState and loads the card trail JSON the page already holds.
- Spine strip: a small function that takes a doc path, finds its stage/part from `work()`, and returns links. About 40 lines.
- CSS: rewrite style.css (402 lines) rather than patch it; it will probably end up shorter.
- The 5 s refresh/pulse already in the script can feed the rail dot and the band; no new endpoint needed beyond what pulse_data gives.

## 7. Ranked changes

| # | Change | Fixes | Effort |
|---|---|---|---|
| 1 | Left rail with four views and routes (/, /build, /cards, /library); delete the tab bar | Overloaded page, three URL schemes, no navigation from /doc/ | M |
| 2 | Now view: live band + "waits on you" list + nine-square stage strip + recent | Question order; running state buried; page length | M |
| 3 | Build view: parts rows with findings nested under each part; delete Progress and Work in flight | Same fact shown four times; table truncation; audit far from its part | M |
| 4 | Cards view: pipeline left, family cards right, card expands in place; hide empty Send toolbar | Decisions tab is a flat list; map and cards live apart | M |
| 5 | Spine strip on /doc/ pages | Dead ends when reading a brief, note or audit | S |
| 6 | New visual system (five colours, three type roles, min 12 px, one bold band) | Clutter, competing colours, small grey content text | M |
| 7 | Library grouped by workflow step with status chips | Documents/Pages dump at page bottom | S |
| 8 | Session drawer with one recommended action first | Large always-open launcher block | S |
| 9 | Deep links: ?c=P2 with pushState, #H1 opens its finding, Esc closes | Back button and sharing a card | S |
| 10 | Mobile bottom bar and full-screen sheets | Long single-column scroll | S |

If only three: do 1, 2 and 3. They remove the clutter and put the answers in the order the owner asks. 4 and 6 come next. Do not build 10 before the rest settles.

## 8. What I would not do

- No framework, no client-side router, no charts. The data is lists and states; a list reads faster than a chart here.
- No dark mode yet; it doubles the colour work for no new answer.
- No search box until the card count passes about 100; the pipeline plus ids is quicker.
- Do not keep both the family map and the parts table on one screen. They answer different questions; give each its own view and link them.
