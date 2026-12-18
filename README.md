# Seakuda Production – Production Record System

Tracks every Battery, UPS, LCD and Cradle unit through its process and test steps. The app is where work is done. The Excel file is generated automatically as the record.

## Start
Double-click **`Start Seakuda.bat`**. It starts the program without opening a website window - open Seakuda in your browser or on the phones as usual. Keep the black console window open while you work; closing it stops the app.

The first start installs the Python components it needs (Flask, openpyxl, waitress, a barcode reader and HTTPS support). Python 3.10 or newer is needed.

## Company password
The first time the app starts, the black console window asks you to set the **company password**. Every phone or PC needs it once, then stays logged in for 180 days.
Change it on **Workers & Excel → Company password**. Changing it logs out every other device.
Forgot it? Close the app and run `python app.py --reset-password` in this folder to set a new one.

## Daily workflow
1. **Choose your name** (top right). Every tick and test result is stamped with your name and the time.
2. **Register units**: use the *New units* button, or scan a serial that isn't registered yet and the app offers to register it. You can scan one by one, paste a list from Excel, or generate a range (e.g. `BT2412-0001 … 0050`).
3. **Work on a unit**: scan its serial number (or press **F2** and type it). Its checklist opens with the **next step highlighted**. On a PC the cursor stays in the scan box, so the next label you scan opens the next unit; to type or scan a value into a measurement or text step, click its box first.
   - *Checkbox* steps → **Mark as done**
   - *Measurement* steps → type the value. If limits are set, it is judged PASS/FAIL automatically.
   - *Pass/Fail* steps → press **PASS** or **FAIL**
   - *Text* steps → enter or scan a value (e.g. battery serial fitted inside a UPS, firmware version)
4. **Failed?** The unit turns red. Fix the problem and press **Retest**. The attempt count is kept, and first-pass yield is calculated from it.
5. At the end, units are packed into a **set** (Sets page). A unit can also be **Scrapped**, with a reason.

## Burn In list
A product with a step called "Burn In" (e.g. UPS, Battery) has a **Burn In list** at the top of its page. It starts empty: a unit goes on the list only when a worker **scans it** into the list's scan box (or presses "Start burn in" on the unit page). Press **Burn In done** on a row (or tick Burn In on the unit) and the unit leaves the list. The ✕ takes a unit off without recording Burn In (scanned by mistake).

## Which units did a process step
On the Summary page, tap any process step (or its "in progress" / "fail" label). A list opens with four tabs: **Done** (who did it and when, with the value), **In progress** (units at this step now), **Failed** and **Not yet**. Tap a unit to open it, or "Go through them" to step through the list.

## Process & Tests page
A step can be set to **run at the same time as the step above** (tick the box when editing it, e.g. UPS Cycle Test next to Burn In). Both steps then get the same number on the Summary page, and a unit counts as "in progress" at each of them until it is done.

Add, rename, reorder, disable steps and set measurement limits for each product. **Disable** asks first. If a step that runs at the same time as the step above gets a different step above it (it was moved, or a neighbour was disabled or enabled), it goes back to running after it; edit it to set it again. Units already completed keep the steps they were completed with. Units still in production pick up new steps.

## Files (`data` folder)
| File | What it is |
|---|---|
| `seakuda.db` | The real database. Don't edit it. |
| `Seakuda_Production_Records.xlsx` | Auto-updated record: Summary, one sheet per product, Test Details (for pivot tables), Process Sequences, Activity Log. **Rewritten after every change, so edits made in Excel are lost.** If someone has it open, the app waits and updates it after it is closed. |
| `backups/` | One database backup per day, last 60 kept. |

## Share on the network (PCs, tablets, phones)
Copy `config.example.json` to `config.json` (next to `app.py`):
```json
{ "share_on_lan": true, "port": 8080, "https_port": 8443 }
```
Restart. The console window shows the addresses:
- **PCs**: `http://<this-PC-IP>:8080`
- **Phones / tablets**: `https://<this-PC-IP>:8443`. Use this one for live camera scanning.

Allow Python through Windows Firewall when asked.

The first time each phone opens the https address, the browser warns that the connection is "not private". That's expected, because the app uses its own certificate. Tap **Advanced → Proceed** (Chrome) or **Show details → visit this website** (iPhone). Then allow the camera when asked.

## Inventory (parts in the store)
**Inventory** (left menu under *Store*, or **More** on a phone) lists the components and parts kept in the store.
- **Add part**: name, part number, category, location, unit (pcs, m, kg…), quantity in stock, a low-stock level, description and photos (on a phone, Add photo can use the camera).
- Search by name, part number, location or description; filter by category or location; **Low stock** shows the parts at or below their low-stock level (the menu shows how many).
- Tap a part to see its photos, details and stock history. **Take out** (say what it is used for), **Add stock** (from which supplier / delivery), or **Count** (set the number really on the shelf). Every change keeps who, when and why.
- Scanning or typing a part number in the main scan box opens that part. On a phone the camera button next to the inventory search reads a part number label (QR / barcode).
- **Find by photo** (live): point the phone at a part. As soon as it is recognised, its name, part number, stock, location and category show at the bottom, with **Take out**, **Add** and **Open** buttons. It needs the same part in two pictures in a row (and clearly ahead of every other part) before showing it, so it does not jump around or guess. A QR code or barcode with the part number in view is read exactly. **Show all matches** lists the closest parts instead. On the http:// address (no live camera) the phone's camera app takes one picture.
- How it recognises: the picture is compared with every part's photos on this PC (colours and outline of the part, then fine details in the same arrangement) - no internet. Tested on 90 hard test photos (tilted, rotated, cluttered, darker, partly covered, far away) of 15 parts including look-alikes. Each picture the worker confirms (by choosing the part) is kept with that part, so it is found better next time (up to 12 per part, not shown in its photos).
- For best results: a clear photo of each part on a plain background, and good light when scanning.
- **Low-stock alerts**: a red warning on the Summary page and at the top of Inventory lists the parts at or below their level, the menu shows how many (on phones a red number on *More*), and taking out stock that makes a part low shows a warning straight away.
- **Export Excel** on the Inventory page downloads the inventory alone (an *Inventory* sheet and a *Stock Moves* sheet). The main Excel file has the same two sheets.
- **Remove** takes a part off the list; its history stays in the Activity Log. Photos are kept in `data/attachments/parts/`.

### Find by photo: how it decides
Each part photo is compared by colours, outline, shared details and a small AI image model (MobileNetV3, 21 MB, downloaded once to `%USERPROFILE%\.cache\torch`). Tested on 210 retaken photos of 70 parts (other angle, light, size, blur): the right part came first in 99% (93% without the AI model) and was named for sure in 91% (58% before). Live: 560 px pictures, two checks at a time.
**Measure** compares the photo too: a part with no size saved is still found ("Looks like it") and its measured size can be saved to it at once; parts of a very different size are not listed.

### Part photos: background removed
A photo added to a part (Add photo, a new part, Measure → Save to this part) is cut out automatically: the part on white, cropped around it (AI model `rembg` / isnet-general-use, about 2 s a photo on this PC; the 180 MB model downloads to `%USERPROFILE%\.rembg` the first time). Things lying next to the part (a cable) are left out. The original is kept:
- **Measure:** the photo kept is only the part, cut along the outline just measured (no card, shadow or corner squares) and cropped close; the result shows it first.
- **Add part:** ✎ on a photo opens the same editor before saving (the form keeps what was typed).
- **Add part:** each photo shows with the background already removed (green *No background*); tap it to switch to *Original* and keep the photo as taken.
- **✎** on a photo: paint over what should go (*Remove*) or come back (*Bring back*), small / medium / large brush, Undo, *Keep all*.
- In the editor, *Auto again* works the background out again with the newest method (e.g. for photos cut before an improvement).
- A part that fills the whole photo (a PCB from close up) is found whole: when only a small piece of it was kept (a piece of tape on the PCB), the photo is looked at again with a margin of table colour around it; holes inside the outline are filled unless they have the table's colour.
- **↺** on a cut-out photo: put back the original photo with its background.
Without `rembg` installed photos are kept as taken.

### Measuring card (screws and other look-alike parts)
Parts that look alike but differ in size (M3x8 / M3x10 screws, M3 / M4) are told apart by measuring them:
1. Print the card once: **Measure** → *Card* (or open `/measure-card`). Print at **100% / Actual size**, then check that the 10 cm line really is 10 cm.
2. Give the parts their size: *Edit* → **Length, mm** (for a screw: without the head, as it is sold - M3x8 = 8) and **Diameter / width, mm** (for a screw: the thread, M3 = 3).
3. **Measure** (Inventory page): lay one part flat in the white area of the card, take the photo straight from above with all 4 black corner squares in it. The app straightens the card, measures the part (a screw: length without the head, thread diameter, standard size such as M3) and lists the parts of that size - the one that **Fits** first. A close-up shows what was measured.
Tested on simulated photos (tilted phone, uneven light, blur): length within 0.2 mm, diameter within 0.1 mm, thread size right every time; the right screw came first in 21 of 21. A bent card or a covered corner square is refused rather than measured wrongly.
How it deals with real photos: the paper's brightness is taken from the paper right around the part (light is rarely even); the part's shadow (an even grey with no texture) is left out; a part may lie partly past the printed frame, on the white paper around it; and because a phone is held close (about 15-25 cm), the raised top of a round part (a screw head 7 mm high) looks pushed outwards - where the camera was is worked out from the 4 corner squares and the ends are moved back. A real M4 x 80 photo measured 80.2 mm, M4, head 6.8 mm. The result shows the nearest standard size (e.g. M4 x 80).
- **Not in the inventory yet?** When no saved part has the measured size, the result asks **Add to inventory** - the form opens with the name (e.g. "M4 x 80 screw"), category, length, diameter and the measured photo filled in.
- **Live:** on the https:// address Measure opens the camera: the card gets a green outline, the part a blue box and the size shows about once a second. When it reads the same 3 times in a row a sharp picture is measured by itself (or tap *Use this*). *Take photo instead* uses the phone's camera app.
- **Measure one part:** every part's page has a **Measure** tile next to *Add photo*. Measure it and tap **Save to this part**: its length and diameter are saved and the measured photo is kept with the part.

### Parts per product (parts lists) and QR labels
- **Inventory → Parts per product**: for each product write which parts one unit uses (e.g. 1 UPS = 1 fan + 4 screws + 1 main board). The card then shows **how many more units the stock is enough for**, and which part runs out first. The product's page shows the same ("Parts in store: enough for 8 more").
- **Product number**: every product and kit can have its own number (Edit on its card). It shows on the card and the product page, is in the Excel *Parts Lists* sheet, can be printed as a QR label, and scanning it opens that product's parts list. It cannot be the same as a part number.
- **New product or kit**: workers can add their own products or kits (a new model, a repair kit…) and give them a parts list. A part's page shows where it is used, with **Add to a product**; the Add part form can put a new part in a product's list straight away.
- **Take out parts for…**: takes out a whole set of parts for N units at once (refused, with the shortage named, if the stock is not enough).
- **Automatic take-out (optional)**, for Battery, UPS, LCD, Cradle and BUB: choose a process step (e.g. Assembly). When it is ticked for a unit, one set of parts leaves the stock - once per unit, written in the stock history with the unit's serial - and un-ticking the step puts them back. Production is never stopped by the stock: if the count is too low it goes below 0 and should be counted.
- **QR labels**: *QR label* on a part's page, or *Print QR labels for this list* under the parts list, opens a page to print (small 3-across or large 2-across labels). The code is the part number (or SKP-<number> for parts without one). Scanning a label - with the scan box, the camera button or Find by photo - opens that part.

## Sets (final stage)
At the end, one Battery + one UPS + one LCD + one Cradle are packed together and shipped as a **set**.
**BUB** (the backup battery that sits inside the UPS) is a record only: it has its own process steps and Excel sheet, but it is not part of sets.
- Open **Sets** (left menu on a PC, or **More** on a phone) and press **New set**.
- Fill each product slot by scanning or typing any serial number (Seakuda puts it in the right slot), by **Choose from list**, or on a phone with **Scan all** (scan the four QR codes one after another).
- Any unit can be packed, whatever its progress (except scrapped ones). A **Failed** unit can be packed too: it shows in red in the set until it passes a retest, or press **Replace** on it to put another unit of that product in its place. Each unit can be in only one set.
- A set is **finished** when all four products are packed, every one of them has all its steps done, and the battery is discharged (see below). The set then shows **Ready to ship**.
- The Excel file has a **Sets** sheet, one row per set with each product's serial number.

## Attaching files to a step
Every process step has **Attach file**. Any file type is allowed: photos, PDF, Excel, Word, and so on. The limit is 50 MB per file, and you can pick several files at once.
- On a phone, Attach file can also take a photo with the camera.
- Pictures and PDFs open in the browser; other files download.
- Files are kept on the laptop in `data/attachments/` (not on GitHub). The Excel file has an **Attachments** sheet listing them.
- Attaching and removing files is written in the unit's history.

## Cycle test results and SOC chart
On a set's page, **Attach file** stores files for the whole set (normally the cycle test CSV). **SOC chart** draws the MB_SOC (%) of each attached CSV as its own line (up to 8 at once); switch between *Time from start* (lines on top of each other, to compare runs) and *Clock time*. Rows where no battery was read (empty MB_SN) are left out. Files are kept in `data/attachments/set-<id>/`.

## Batches (production runs)
Each production run is a **batch** (e.g. "Batch 2 – 8 sets for ACME, delivery 31 Jan"). New units and new sets always go into the **current batch**; workers never choose. Summary, product lists, Sets and Failure analysis show one batch at a time - tap the batch name at the top to look at an older one. Searching a serial number looks in every batch.

- **Start new batch** (Batches page): name, planned sets, customer, delivery date. It can close the old batch at the same time and move what is unfinished (sets not finished, and units not in a finished set) into the new batch. Finished sets stay in the old batch.
- A **closed** batch is read-only but everything stays viewable. **Reopen** it if something must be corrected.
- Each batch has a **Report** (sets finished, units, first-pass yield, where units failed) and its own **Excel** download. The main Excel file has a Batch column and a Batches sheet.
- **Target units per product** (in Start / Edit batch, with a "Same for all" box): each product card on the Summary page then shows "N more needed" and "X of Y completed".
- A unit left over in a closed batch: open it and press **Move to current batch**.
- Closing a batch keeps its finished sets in it; everything else can be moved to the current batch.

On the Sets page each packed product shows how far its own process steps are (Done / 5/8 steps / Failed). A set shows **Ready to ship** only when every product is packed, every step is done and the battery is discharged.

## Before shipping: battery discharge
Each set page has a *Before shipping* box: measure the battery %, then **Scan battery QR & confirm** (the QR must be the battery packed in that set) or **Confirm without scanning**. Above 30% is refused (change with `ship_soc_max` in config.json). The last SOC in the set's cycle test file is shown as a hint. A set counts as finished only when all products are packed and this is ticked. The Excel *Sets* sheet has Discharged To / By / At columns. Scanning a packed battery on the main page shows the same check on the battery's page, already counted as scanned: enter the % and confirm.

## Cycle test auto-tick
When a cycle test report (CSV) is attached to a set, every product in that set gets its *cycle test* step ticked automatically (any step whose name contains 'cycle test'; remark: 'Auto-ticked: cycle test report ...'). Units packed later into such a set are ticked too. Steps already recorded, or un-ticked by a worker, are left alone. Existing sets are caught up once when the app starts. Removing a set's last test file takes those automatic ticks back.

A cycle test step added later (e.g. "Cycle Test" for LCD or Cradle) is ticked automatically for every unit in a set that already has a test report - right away when the step is added, or at the next start for steps added while the program was older. Steps that already have records are left alone, so a worker's un-tick is kept.

## Backup
Once a day the app saves the records (database + Excel file) as a zip in `OneDrive\Seakuda Backup\daily` (the last 30 days are kept) and copies every attached file to `OneDrive\Seakuda Backup\attachments`. Without OneDrive it uses `Documents\Seakuda Backup`; set `backup_dir` in config.json to choose another folder. Status and a **Back up now** button are on the *Workers & Excel* page. To restore: close the app, copy `seakuda.db` from a zip into `data\`, copy the `attachments` folder into `data\`, start the app.

## Start automatically
Run `powershell -ExecutionPolicy Bypass -File install-autostart.ps1` once: the app then starts minimized whenever you sign in to Windows (add `-Remove` to undo).

## Failure analysis
**Failure analysis** (side menu, or More on a phone) shows, for each product, a bar for every process step with how many times it has failed (Today / 7 days / 30 days / All time). Failures that later passed a retest still count; 'open' means units still failed there now. Click a bar to see the serial numbers, then open them one by one.

## Failed units
On the Summary page, click **Failed / on hold** (or *Failed* under a product, or the red *fail* tag on a process step). The first failed unit opens, and **Next ›** goes to the second, third and so on.

## Language (English / 中文 / Bahasa Melayu)
Each phone or PC picks its own language: **More → Language** on a phone, the globe button at the top on a PC, or the buttons under the login box. The choice is kept on that device only, so every worker can use the language they read best. Serial numbers, names, step names and anything typed by workers stay as they were written. The Excel file stays in English. The translated words are in `static/i18n.js`.

## When the connection drops
If a phone loses the connection, these are still saved on the phone: ticking, failing or adding a remark to a step, the Burn In list, the battery discharge check and stock in/out/count. An orange bar shows "No connection · N waiting to send", and the step shows "Waiting to send". When the connection is back, everything is sent by itself, in order, with the time it was really done. Sending twice never makes a double record. Pages the phone has already opened can still be viewed while offline. Things that need the server (attaching files, new units, photos) ask you to try again when back online. Tap the bar to see the waiting list or send now.

## Scanning with a phone camera
On phones the big blue **Scan** button (bottom bar) opens the live camera. It also appears in *New units → Scan / type* and next to *Text* steps.
- Hold the phone **about 20 cm away** and fit the **QR code** inside the square. The 1D barcode on the label is ignored.
- It reads automatically, then beeps and vibrates.
- If it says *"Picture is blurry"*, move the phone a little further away. iPhones can't focus closer than about 15–20 cm.
- Use **2×** zoom (where the phone offers it) and **💡 Light** in dark places.

The QR code is read on the phone itself, and also by the Seakuda program. Each scan's result is written to `data/scan_log.txt` for troubleshooting.

## Open it over the internet (Tailscale Funnel)
Tailscale is installed on this laptop as **seakuda**. With the app running, it is reachable from anywhere at a fixed https link: `https://seakuda.<your-tailnet>.ts.net` (run `tailscale funnel status` to see it).
The laptop must be on, awake and running Seakuda. To switch the internet link off: `tailscale funnel --https=443 off`.

## GitHub
Only the program is on GitHub. The `data` folder (database, Excel, backups) and `config.json` are kept out on purpose by `.gitignore`. Records stay on the PC or server running the app. Back up `data/backups` yourself (USB drive or network share).
You can also put the Excel file on a shared folder with `"excel_path": "S:\\QA\\Seakuda_Production_Records.xlsx"`.

## Logo
`static/logo-full.png` (full logo) and `static/favicon.png` (browser tab icon) are the Seakuda company logo. To change the logo, replace these files with new ones of the same names.

## Production line pages (read only)

A section of its own (side menu *Production line*, phone *More*), marked "Production line records · read only"
on every page so it is never mixed up with Seakuda's own products and batches:

- **Line overview**: today's finished products, tests, failures, units waiting for HiPot; the last 14 days per
  station; recent finished products, recent failures, work orders. Refreshes every minute (the server keeps the
  figures 30 s, so many viewers are one query).
- **Work orders**: every serial number a work order covers (and the parts inside them) with the latest result
  at each station (sorting, polarity, welding, assembly, functional, PCBA, HiPot); filter to failed ones.
- **Trace**: see below.
- **FT export**: functional test results, one CSV per test run (`<serial>_<time>.csv`, the same columns as the
  station programs' own export) in one ZIP; filter by work order, product/part, test type and dates (at most 5000 runs).

Their database is never written to: a read-only session, at most 3 lookups at the same time, 15 s per query.

## Trace (production line records, read only)

*More → Trace* (or *Trace* in the side menu) looks up a serial number or work order in the production line's
own database (the station programs BS / PC / WD / BC / FT / HP in Seakuda_Production_SW): what is inside it,
what it is fitted in (or was taken out of), and each station's result; tap a result for its cells, welds,
steps or the polarity picture. It only reads (read-only session; use the read-only account `dash_ro`).

Set it up in `config.json` (never committed), on a PC that can reach the production network:

```json
"production_db": {"host": "192.168.100.2", "port": 5432, "dbname": "production_db", "user": "dash_ro", "password": "..."}
```

Needs `psycopg2-binary` (in requirements.txt).

