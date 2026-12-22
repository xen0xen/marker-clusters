# Marker Clusters: full guide

The [README](../README.md) has the short version. The in-app **?** help explains every screen with pictures.

**Download**: take the zip for your system from [Releases](https://github.com/xen0xen/marker-clusters/releases) (`…-windows-dist.zip` or `…-mac-dist.zip` for a new install, `…-update.zip` to update). Or clone this repository: the scripts are the same.


Start from a marker's look and tags, find similar shots across your Stash library, and jump straight to their timestamps. The search is visual: it compares what is on screen, not just titles and tags.

## What it is for

- **Made for the phone.** Use it from an iPhone (or any phone browser): thumbnails, one-hand controls, paged lists light enough for a phone's memory, and playback handed to Stash, Stashy or a player app at the marker time. On a computer's browser it shows bigger cards and the marker details in a side panel.
- **Similar shots.** Markers are grouped by look and tags (Auto), you can build your own groups from examples (Custom), and with Sprite search find similar moments in videos that have no markers yet. Sprite search also takes words (Look), matched against the pictures themselves.
- **Your own data per marker.** Stash has no rating or performers per marker. Marker Clusters keeps them: a **rating** (by hand or through head-to-head **rating battles**) and the **performers actually in the marker**. Saved in Marker Clusters only, never written to Stash.
- **Rankings.** The Wall tab ranks markers, also within one look (an Auto or Custom cluster).
- **Help identifying performers** with Visage face recognition.
- **Download a marker**: its stretch of the original video (seconds, original quality), a version with the studio code and time burned in, or Stash's preview.
- Stash data is only read, unless you turn on Tag editing (then marker tags can be added and removed, with Undo).

Press **?** at the top of the page for the illustrated help (every screen, item by item).

## Overview

```
[Windows PC or Mac]                                  [Phone]
  Stash ──→ marker_cluster.py (server) ←── browser opens http://PC:8766 (home Wi-Fi or Tailscale)
```

- All processing happens on the **computer**, next to Stash. The page is served by the script, so opening `index.html` directly won't work.
- The phone only needs a browser. Use the same Wi-Fi, or Tailscale to connect from anywhere. Nothing is installed on the phone.
- Keep `serve.bat` (Windows) or `serve.command` (macOS) / `serve.sh` (Linux) running while you use it, with Stash running too.
- Sections 1–5 describe Windows. On a Mac the steps are the same with `.command` scripts; see **macOS** below. For Linux see **Linux**.

## 1. Setup (once)

### 1-1. Place the files

Use the **-dist** zip for your system (`marker-cluster-<version>-windows-dist.zip`). It contains a `marker-cluster` folder; put it somewhere such as `C:\marker-cluster`.

### 1-2. Double-click setup.bat

No separate Python install is needed. setup.bat gets [uv](https://docs.astral.sh/uv/) into the folder's `tools` subfolder, which downloads Python 3.12 there too: nothing is installed for the rest of the PC, and deleting the folder removes it all. Then it installs the libraries; PyTorch is large, so this takes several minutes. (If uv can't be downloaded, setup uses an installed Python 3.10 or later instead, as older versions did.)

If the PC has an NVIDIA graphics card, setup asks whether to use it (CUDA). Say yes: vectorizing markers and sprites becomes several to tens of times faster (about 2.5 GB more to download). The build is chosen from the card and driver (RTX 20 / GTX 16 or newer with driver 580+: CUDA 13.0; older cards or drivers: CUDA 12.6). If the driver is too old, update it and run setup.bat again. Running setup.bat again also switches between the GPU and CPU builds.

When it is done, setup starts Marker Clusters (the serve window) and the browser opens the setup page, `http://127.0.0.1:8766/setup`. If Windows shows a security alert, tick **Private networks** and press "Allow access".

## 2. Connect to Stash and import markers

On the setup page:

1. **Connect to Stash**: the address you open Stash at on this PC (usually `http://localhost:9999`), and an API key only if Stash has a username and password (Stash → Settings → Security → API Key → Generate). Press **Check and save**: it shows how many markers Stash has.
2. **Import your markers**: press **Import markers**. The first run downloads the image model (about 600 MB); then every marker's preview becomes image vectors. The page shows progress; you may leave it, but keep the serve window open. When the import finishes, Marker Clusters opens.
3. **Stash plugin** (optional, recommended): **Add to Stash** copies the plugin into Stash's plugins folder and reloads Stash's plugins (section 4).

Stopping the import keeps what was done; Import markers continues from there. Later, Settings → **Update from Stash** gets new and changed markers (only those are processed), and with the Stash plugin (section 4) it happens by itself. To change the Stash address or key later, open Settings → **Stash connection** (the same page, `/setup`), check and save, and restart.

The address and key are kept in `cache/connection.json`. Installs from before 1.47.0 keep using `settings.bat` (`STASH_URL`, `STASH_API_KEY`) until the setup page saves a connection; from then on that is used. `fetch_test.bat` and `fetch.bat` still work for importing from a window.

## 3. Open it on the phone

1. Double-click **serve.bat** (or start it from Stash, section 4). The window shows:
   ```
   Open on this PC:  http://127.0.0.1:8766
   Open on phone:    http://192.168.x.x:8766
   ```
2. On the first run, Windows may show a security alert. Tick **Private networks** and press "Allow access".
3. Open the phone address in the browser. With Tailscale, use the PC's Tailscale name or IP instead. Adding it to the Home Screen is handy.

**If it doesn't connect**

- Check that `http://127.0.0.1:8766` opens in a browser on the PC. That tells you whether the problem is on the PC or the network.
- On the same Wi-Fi: in Windows Settings → Network & internet → Wi-Fi (or Ethernet) → your network, the **network profile must be "Private"**. "Public" blocks the phone.
- With Tailscale: check that Tailscale is on on both devices.

## 4. Recommended: the Stash plugin

With the small plugin in `stash-plugin/marker-clusters`:

- **Start Marker Clusters** from Stash: Stash → Settings → Tasks → Plugin Tasks → Marker Clusters → **Start Marker Clusters** opens the serve window, unless it is already running. It works once serve has been started on this PC at least once (serve notes where its folder is), and only when Stash runs on the same PC as a normal program (not as a Windows service or in Docker, which can't open a window there).
- **Notices**: Stash tells Marker Clusters when markers or scenes are added, changed or deleted, so new markers come in without pressing Fetch.

To add it, press **Add to Stash** on the setup page (Settings → Stash connection). That works when Stash runs on this PC. Or add it as a plugin source, so Stash also keeps it up to date: Stash → Settings → Plugins → Available Plugins → **Add Source** with `https://raw.githubusercontent.com/xen0xen/marker-clusters/main/stash-plugin/index.yml`, then install "Marker Clusters"; later Check for updates offers new versions. Otherwise, or if either reports a problem:

1. Copy the folder `stash-plugin/marker-clusters` into Stash's `plugins` folder (next to Stash's `config.yml`, e.g. `C:\Users\you\.stash\plugins`).
2. Stash → Settings → Plugins → **Reload plugins**. "Marker Clusters" appears.

Then:

1. The plugin runs with Python (standard library only). If Stash can't find Python, set Stash → Settings → System → **Python executable path** (any Python 3 works, e.g. `C:\marker-cluster\.venv\Scripts\python.exe`).
2. If Marker Clusters doesn't run on the same PC at port 8766, set the plugin's "Marker Clusters address" in Stash.
3. Check with Stash → Settings → Tasks → Plugin Tasks → Marker Clusters → **Send a test notice**: Marker Clusters' Settings → Automation then shows "Last notice from Stash … Test".

What happens on a notice is chosen in Settings → **Automation**, one switch each:

- **Fetch changed markers** (on): fetches the changes about 20 s after the last notice.
- **Generate previews for new markers** (off): asks Stash (`metadataGenerate` with only those marker IDs, no overwrite) to make their previews, then fetches them when Stash's jobs are done. Adds files to Stash's generated folder; changes no data.
- **Refresh the scene list** (on): for Scenes and Sprite search prep.
- **Sprites of new scenes**: set in Settings → Search → Background work → **New scenes**: Off, Right away (once Stash
  has generated their sprites), or In the time set there (night or idle).

Clustering never runs automatically; Re-cluster gets a dot when new markers arrive. Stash has no hook for "generating finished": only while something is waiting (markers still "Pending Generate", new scenes without sprites) does Marker Clusters check Stash's job queue, every 30 s, for up to 24 h. Stash runs the plugin once per changed item, so a big scan starts it many times (each run is short). Notices that arrive while Marker Clusters is off are lost, but the next Fetch catches up. Notices come from the same PC, so they need no password.

### Also in the plugin source: Marker Maker

A separate plugin that makes scene markers from the player on Stash's scene page: start and end by shortcut (keys or mouse buttons), a range on the seek bar with draggable ends, the primary tag from chips, and the preview generated after saving. Install "Marker Maker" from the same plugin source (Available Plugins). It doesn't need Marker Clusters; with the Notices above, the markers made with it come into Marker Clusters by themselves. Its *Marker Clusters button* setting adds a button that opens the scene in Marker Clusters. Shortcuts and settings: [its README](../stash-plugin/markerMaker/README.md).

## 5. Optional: search preparation

Not needed for clusters, ratings or battles. Both are slow on a large library, so they run only when you start them, and can be stopped and continued later. Links are in Settings → Search preparation.

- **Sprite search prep**: vectorizes the sprites (thumbnail grids of whole videos) so Search sprites can find similar moments anywhere. Hours for a large library; see below.
- **Semantic search prep**: text vectors of scene titles and details, so searches match by meaning. Run `setup_text.bat` once for the neural models; TF-IDF works without it.
- **Performers**: press Update from Stash on the Performers page once to import performers.

## macOS

The macOS package has `.command` scripts in place of the `.bat` files. Everything else (pages, cache, options) is the same.

| Windows | macOS |
|---|---|
| setup.bat | setup.command |
| settings.bat (Notepad; optional) | settings.sh (TextEdit; optional) |
| fetch_test.bat / fetch.bat | fetch_test.command / fetch.command |
| serve.bat | serve.command |
| setup_text.bat | setup_text.command |

1. **Place the files**: extract `marker-cluster-<version>-mac-dist.zip` and move its `marker-cluster` folder to e.g. your home folder.
2. **Allow the scripts**: macOS blocks scripts downloaded from the internet. Open Terminal and run once (drag the folder into Terminal to fill in its path):
   ```sh
   xattr -dr com.apple.quarantine ~/marker-cluster
   ```
   Alternatively, after a blocked double-click, open System Settings → Privacy & Security and press "Open Anyway" (once per script).
3. Double-click **setup.command**. Like setup.bat, it gets its own Python into the folder, installs the libraries, then opens serve.command in a new Terminal window and the setup page in the browser (section 2). There is no GPU question: Apple silicon uses its GPU (MPS) automatically.
4. If the macOS firewall asks whether Python may accept incoming connections, press "Allow".

Notes:
- On Apple silicon (M1 and later), the image and text models use the GPU (MPS) automatically.
- The scripts keep the Mac from idle-sleeping while they run (`caffeinate`). A closed lid or manual sleep still stops the server, so the phone can't reach it then.
- fetch options work from Terminal: `./fetch.command --flips`, `./fetch.command --model ViT-L-14 --pretrained laion2b_s32b_b82k`.
- Command lines in this guide use Windows paths like `.venv\Scripts\python`; on a Mac use `.venv/bin/python`.
- `common.sh` holds shared script code; don't run it on its own.

## Linux

The Linux package has `.sh` scripts, run in a terminal. Tried on Ubuntu 24.04 (x64); other systems should work but are not tested.

1. Extract `marker-cluster-<version>-linux-dist.zip` and go into its `marker-cluster` folder.
2. Install ffmpeg with your package manager if it is missing (`sudo apt install ffmpeg`).
3. `./setup.sh` (once). Like setup.bat, it gets its own Python into the folder and installs the libraries. PyTorch is the **CPU build**; with an NVIDIA card it asks whether to use it (no, unless you answer y: about 2.5 GB more to download, vectorizing several to tens of times faster). Run it again to change the choice.
4. `./serve.sh`, then finish the setup in the browser (section 2). `./fetch.sh` imports from the terminal, `./setup_text.sh` adds the neural text models.

Notes:
- **No desktop on that computer** (a server, a NAS): the setup page opens only on the computer itself. Put `STASH_URL` (and `STASH_API_KEY`) in `settings.sh`, run `./fetch.sh` once, then `./serve.sh`.
- The background schedule's "when idle" cannot read the mouse and keyboard on Linux; use its hours instead.
- **Start by itself** (systemd, as your own user): save this as `~/.config/systemd/user/marker-clusters.service` with your folder, then `systemctl --user enable --now marker-clusters` (and `loginctl enable-linger` to keep it running while you are logged out):
  ```ini
  [Unit]
  Description=Marker Clusters

  [Service]
  ExecStart=/home/you/marker-cluster/serve.sh
  Environment=MC_NO_BROWSER=1
  KillSignal=SIGINT
  Restart=on-failure

  [Install]
  WantedBy=default.target
  ```
- Docker: there is an example to build on, without support: [DOCKER.md](DOCKER.md).

## Updating

**From Settings (recommended)**: Settings → **Updates** shows this copy's version and the newest release on GitHub; **Update** downloads that release's update zip for this system, checks it against the SHA-256 GitHub keeps for it (a mismatch changes nothing), copies the program files it replaces to `backups/update-<old version>-<time>/`, puts the new ones in place, installs new Python packages if `requirements.txt` changed, and restarts. Your files are never touched: `settings.bat` / `settings.sh`, `cache/`, `tools/`, `backups/`, and anything not in the update zip. If `serve.bat` / `serve.command` / `serve.sh` itself changed, close the server window and start serve again. **Check by itself once a day** (on by default) asks GitHub's release list a minute after start and then daily; when there is something new, a dot shows on the ☰ button on every page, the menu starts with "Update to …", and a note at the bottom appears once per release (Later hides it for that release). Turn it off and nothing goes to GitHub until you press Check for updates. Test builds (`-test`) are not on GitHub; a public release with the same number counts as newer.

**By hand**:

Each release comes as zips per system, with the version in the name:

| Zip | Use | Settings file |
|---|---|---|
| `marker-cluster-<version>-windows-dist.zip` / `-mac-dist.zip` / `-linux-dist.zip` | New install, sharing | Included (blank template) |
| `marker-cluster-<version>-windows-update.zip` / `-mac-update.zip` / `-linux-update.zip` | Updating an install | Not included, so your settings stay |

Each contains `marker-cluster-<version>-<system>-<kind>/marker-cluster/<files>`. To update, copy the files from the update zip's `marker-cluster` folder over yours, press Settings → Restart server, and reload the page. `VERSION.txt` holds the version, and the serve window shows it at start.

## Using it

The **?** help page explains every screen with screenshots. The main ways to use it:

- **Find among your markers**: Auto groups alike markers. Tap a thumbnail for the details, then **Stash ↗** or the player button to play from the marker time.
- **Rank within one look**: rate markers (stars, or rating battles), then on Wall sort by **Rating: high first** and choose a cluster under **All clusters** (an Auto cluster, i.e. a look the tool found, or a Custom cluster you built). Only that kind of shot competes.
- **Divisions (a genre's own ranking)**: on Wall, set the filter (text, cluster, Rated / Unrated / Performers edited, performer group), then the crown button at the end of the filter row (lit while a filter is set) and name it; names are unique. A division is live: its markers are worked out again with the same filter each time, so markers added since (a performer group's new markers, say) are in it. Its ranking is a **ladder**: it starts in the order of the overall rating (unrated markers below), and markers joining later start at the bottom. **Battle** opens the division battle:
  - **Choose your challenger**: three candidates (one from near the top, one that hasn't fought here or not for a long time, one with few bouts). Tap one to see it (its preview plays), tap again to start; the refresh button shows three others.
  - **A round** is up to 7 bouts. The challenger meets markers above it, spaced so that each win takes it a good way up and 6 wins reach #2; a win takes the beaten marker's place (the ones in between move down one). The 7th bout is the **title match** against the champion: 7 straight wins make a new champion from any place. After a loss, the bouts left narrow down where it belongs between the marker that beat it and the place it last took (or below where it started, if it lost its first bout, so a marker can also go down). The boxes at the top show the round: ✓ / ✗ for bouts played, the crown while the title is still in reach.
  - When the round ends a stamp shows how it ended, then a result card (**Round over** or **New champion**): where it started and ended, who stopped it, the round's boxes, **Again** (the same marker) or **Next challenger**.
  - Division bouts never touch the overall rating or the loss counts, except the **title match**, which counts as an overall battle too, whoever wins (the cards show the overall ★ then). Below the buttons: members, bouts, the champion's defenses and the ladder around the two (tap a thumbnail to open the marker), with Champion / Challenger / Opponent tags.
  - The **Divisions** tab shows each division's champion and the next four; the colors button picks each division's color and **Reorder** sets their order. A champion's **defenses** are title matches it won; its frame gets a tier from them: Bronze from 1, Silver 3, Gold 5, Diamond 10. **Hall of Fame** lists the longest reigns of all divisions. In a division: **Contenders** (its ladder, each with its last five bouts as ✓ / ✗), **Lineage** (title history), **Rename** (keeps its battles and history), **Edit filter** (its filter on Wall with a bar in its color: change it and **Save filter**), **Reset** (its ladder and title history start again from the overall rating; its bouts are kept aside, not deleted) and **Delete** (off the tab; its battles are kept). A division on an Auto cluster finds the cluster again after a re-cluster by its markers. Tags for clustering are in the page menu (☰ → Tags for clustering).
- **Find shots that aren't markers yet**: build a Custom cluster from examples, press **Search sprites**, play from a result and add a marker in Stash.
- **Mark up a whole scene**: Scenes → a scene → **▦ Sprite** shows every sprite frame with existing markers labelled; tap a frame and open Stash or Stashy at that time to add a marker.

## Screens (reference)

Short notes on behavior that the help page doesn't go into.

- **Filter row**: × inside a filter box clears it; the options button (sliders) next to the filter boxes of Auto, Custom and Wall opens a small menu: **Clear filter** (text and options), **Show** (All / Rated only / Unrated only, Auto and Custom; shown as a chip with × under the row while on), **Search in** (All, Marker tags, Scene tags, Scene: title, file, studio, code, Performers; studio and code come from the scene list). The options button is outlined while the menu is open; it shows the choice when it isn't the default. In Auto and Custom, **★** next to it shows rated markers only. Remembered per device.
- **Pages**: long lists (Wall, Custom suggestions, an expanded Auto cluster, Scenes, Performers, Sprite search, Missing tags, Sprite search prep) come in pages (‹ Prev · page number · Next ›). Wall uses 45 per page, the others 60. Only the open tab keeps its thumbnails, and a closed details sheet lets go of its preview, so a phone holds little in memory.
- **On a computer** (a wide window with a mouse): bigger cards, and marker details open as a panel on the right; click another thumbnail to switch, × or Esc to close. Phones and tablets keep the phone layout.
- **Custom**:
  - With no members yet, every marker is listed as a suggestion (rated first, then newest; the filters apply), so you can start one by tapping ○.
  - **Reset** (between Save and Delete): empties the open cluster (saved ones are saved empty); the toast's Undo puts the members back. In Ignored it brings every ignored marker back.
  - **New custom** (the cluster not saved yet) keeps its own members while saved clusters are open (also across restarts). New asks first when it has members.
  - **Recommended** (built in, experimental): unrated markers you'll probably like, predicted from your ratings (recommend.py). Three clues: *near* (ratings of the 5 most similar rated markers by image), *performer* (the average rating of the performer's rated markers, pulled to the overall average when there are few) and *tags* (the same per marker/scene tag). How much each counts is fitted on your rated markers, and the check shown is "Fit check (not held-out)": Spearman ρ between the predictions and your ratings (0 = chance, 1 = the same order). Each marker's clues leave the marker itself out, but the weights are fitted on all rated markers, so this is an in-sample check and optimistic, not a held-out test. Cards show ≈ the predicted rating and the main reason; at most 2 per scene; every 4th is a "check" pick (new performer, nothing alike rated). The filters apply. To remove the feature, delete recommend.py and the /api/recommend route.
  - **Ignored** (built in): tap ○ on markers there to ignore them (for example black screens an ignored tag can't keep out). Ignored markers are left out of clustering and of everything else (Auto, Wall, Custom suggestions and member counts, battles, Missing tags, Scenes' marker counts, Tag all, Search sprites); × on one brings it back. Their rating stays as it was. Auto clusters drop hidden markers right away; Re-cluster to work the clusters out without them. Kept in `sets.json`.
  - ○ on a suggestion adds it to Members right away, but the suggestions are not searched again until **Update suggestions**: paging keeps the list of the last search (the first 240 come in one go, so pages 1–4 need no request).
  - Markers shown but not picked are recorded (unused for now).
- **Gone** (Settings → Gone, off by default): a record of what was deleted in Stash. When on, markers deleted in Stash are left out of clustering, search and every list (Auto, Wall, Custom, Unlike any other) and are shown only on the Gone page (turn Gone off and they are back, marked Deleted); and each scene list update (Sprite search prep → Update, or by itself with the Stash plugin) and performer list update notes the scenes and performers that disappeared: their details from the last list and your own records of them (👍 / 👎, comments). ☰ → Gone lists them with the markers Marker Clusters keeps as deleted, newest first, with a filter, notes (Note: kept on the Gone page only, not on Feedback; the filter searches them) and a reason to tap on each (Not my taste / Quality, e.g. low quality or burned-in subtitles or logos / Duplicate / Space / Broken), so a later "what you would delete" suggestion can tell taste from housekeeping. Under "What to keep": a summary of a scene's look (its average sprite vector and up to 4 frames that differ most, a few KB; on by default) and one small still (the scene screenshot already cached; off by default: a picture of deleted content stays on the PC). Sprite vectors and preview videos are never kept. Not recorded when more than a third of the list disappears at once (a library Stash can't reach). Something that comes back in Stash leaves the list. Forget drops one record; Settings → Gone → Forget all records drops them all (markers deleted in Stash stay, as before). Files in `cache/gone/`.
- **Wall → Sort → Unlike any other**: markers with nothing much like them in other videos first: for each marker, 1 − its average similarity to its 5 closest markers in other scenes, in the image space Auto uses (the tuned one when present). Rare looks, where hidden finds may be; odd frames come up too. Worked out when chosen (a second or two), then kept until markers change.
- **Wall → All clusters**: Custom clusters and the current Auto clusters ("Auto (look)"). Auto clusters change on Re-cluster; if the chosen one is gone, the filter goes back to All clusters.
- **Marker details**:
  - The round buttons at the top: player, **Scene** (this marker's scene details on the Scenes page), **Sprite**, **Battle**, **Stash**, and × to close.
  - **Battle** opens **Rating battle**, **Scene battle · N** (when the scene has other markers) or **Gem hunt**; the Battle button is outlined while the menu is open.
  - **↗** after the scene name opens that scene's details in Scenes (new tab).
  - **Tags**: with Tag editing on, tapping a marker tag removes it from the marker in Stash (held a few seconds first with a red frame, a new one shows a green frame; tap it again to take it back; see Tag editing; logged; Undo in the toast or in Settings → Recent edits). The primary tag can't be removed here. Struck-through tags are ignored tags (switched on the Tags tab only).
  - **Preview**: Stash's preview (animated webp, or the mp4 with Settings → Preview in marker details → Video), fetched through the server (`/preview/<id>.webp|mp4`, byte ranges for Safari) and kept in `cache/previews/` (with clips, about 1 GB). If autoplay is refused (e.g. Low Power Mode), a ▶ appears.
  - **Download** (⤓): "Original quality" cuts the marker's stretch (end time, or 20 s) from the original video with ffmpeg, without re-encoding (seconds; the start may be a few seconds early, at the previous keyframe). "Original + watermark" re-encodes it (libx264, shorter side at most 1080 px) with "<studio code>  <time in the original video>" burned in at the bottom right, starting exactly at the marker; slower (roughly seconds for 1080p, tens of seconds for 4K). "Preview video" saves Stash's preview; "Preview + watermark" re-encodes that small preview with the same watermark (its size kept; a few seconds). Names: `<studio code> <hh-mm-ss> m<marker id>.mp4` (scene title if no code; " wm" / " preview" / " preview wm" for the other kinds). Cuts are kept in `cache/clips/`. ffmpeg is found via `FFMPEG` in settings, then PATH, then the copy Stash uses (`~/.stash`). If the video file is on this computer it is read directly, otherwise through Stash's stream.
  - **▦ Sprite**: the scene's sprite frames (`/scene?id=<scene>&m=<marker>`), straight from Stash's sprite and VTT (no vectorizing needed). Frames inside the marker are outlined; other markers are labelled on the frame where they start, "+N" when a frame has more (tap the frame to list them; tapping a name sets the play buttons to its start). Markers outside every frame go to the nearest frame.
  - **Same scene**: the scene's other markers in time order, with rating (hidden and deleted ones left out).
  - **‹ ›** over the preview step through the markers of the list the details were opened from (the cards of that page). The custom row: pick the cluster (**New custom** or a saved one), **Add to custom** (keeps the details open; then a red **Remove from custom**), and **View** → **Suggestions** (Custom tab, that cluster) or **Ranking** (Wall filtered by it; saved only). **Similar moments** opens Sprite search with only this marker as the example (`/find?marker=<id>`).
  - On a phone, opening details lets go of the Wall's playing videos (they start again on close); on a computer the Wall keeps playing beside the panel.
- **Marker rating and performers** (kept in `cache/marker_meta.json`, never written to Stash, kept across fetches):
  - **Rating 0–100**: stars set 20…100 (tap the same star to clear), the slider sets an exact value. **Clear** removes the rating and the loss count (shown as "3 lost" next to the rating).
  - **Performers**: a marker starts with its scene's performers. Tap one to take them off this marker, or add someone else; "Use scene performers" goes back. The marker's own performers are used by all marker filters, performer groups and the Performers page. Sprite search stays scene-based.
- **Rating battle** (`battle.html`, results in `cache/battles.json`):
  - From a marker: **Being rated**: it stays on top for 7 battles whatever the results (the header shows Being rated · 3/7 and one chip per battle), each against a rated marker near its current rating, so its rating narrows down; an unrated marker gets a rating from its first battle, and leaving early keeps what those battles showed. Ratings are not shown before a pick (they would sway it). When the 7 are done, a **Rated** card shows its rating before and after and the seven results; **Start a new climb** starts the next part. **A new climb**: it does not go on with that marker: two fresh markers from the bottom of the ratings meet, and the winner stays on and climbs, mostly against markers near its rating, sometimes a "check match" further away; markers sharing an Auto or Custom cluster are preferred and pairs that met recently are avoided; after a run the top one steps aside for another. One that keeps losing comes up less and less.
  - **Scene battle** / **performer battle** (Performers → Battle): first winner stays on against every other marker of the scene / performer, rated or not, once each in random order (shown as Scene 2/5; unrated ones that lose stay unrated, their results are kept); the winner then goes on as the starting marker.
  - **Gem hunt** (Battle → Gem hunt): the marker takes on up to 7 random unrated markers (not hidden, deleted or blank), one by one. When one wins it's a gem: that battle is saved (the starting marker's rating drops; if it ends up very low, its loss counts too) and the gem goes on to the usual 7 placement battles as the starting marker; when none wins no ratings are saved (only the losses below). Markers from a scene that already has a rated marker come up less often. When a challenger loses, the other unrated markers of its scene come next (once each, labeled "Same scene"), so a weak scene shows up as a run of losses; then the random picks go on.
  - **Losses** (`cache/losses.json`): unrated and very low-rated markers count the battles they lose (draws don't count; in Gem hunt, a challenger beaten by the starting marker). The count is cleared once the rating rises, so losses between well-rated markers don't count; Undo takes it back too. Markers with losses come up less in Gem hunt and as rating-battle opponents (not in the scene / performer qualifier). A low-rated marker that keeps losing is greyed out on Wall: its thumbnail video doesn't play and is deleted (made again if it rises). One that has lost so often that it no longer comes up in battles gets a red frame on Wall. Wall, Scenes and Performers sort by losses (scenes and performers by the sum over their markers), to find what you might delete in Stash to free up space. The exact rules may change.
  - After each pick all ratings are worked out again from all results (`ranking.py`, Bradley-Terry): the rating you gave by hand is the starting point. The rating shown comes mostly from the order, so ratings spread over 0–100. Undo takes the last pick out. Setting a rating by hand makes that the new starting point; once battles have begun it means "about where markers shown with that rating are now". A marker gets a limited number of battles per visit.
  - **Copy tags** (needs Settings → Tag editing): below the buttons (scroll down) are the bottom marker's tags and its scene's tags that the top marker lacks (ignored tags left out). Tap the ones that fit; the top marker's frame turns gold. **Save** adds them to the **top** marker in Stash, as marker tags, in the background (held like the other one-marker edits, see Tag editing). Picking the winner only decides the battle; picked tags that weren't saved are dropped. The toast has Undo. Each tag is a tag edit (label "Battle") in the tag edit log.
  - Each card's title line (what Settings → Viewing → Title on big views picks, then the time) ends with a speaker (sound for that card only; each new pair starts muted) and ↗ to the marker details; neither is a vote. The top card's label says its part: Placing · 3/7, Defender, Scene champ, Champion · 3; Gem hunt's bottom card is the Challenger. When the phone holds the videos back (Low Power Mode) the VS mark says Tap, and the first tap starts them instead of voting. Playback pauses in the background. Keys on a computer: ← top wins, → bottom wins, ↓ draw, S skip, Backspace undo.
- **Tags tab**: tap a tag to ignore or use it. Spaces = AND, `-word` excludes (width and case ignored). "Ignore all shown" ignores every tag listed. `S n` is the count as a scene tag. **Missing tags ↗** is here.
- **Settings** (five groups: Viewing, Stash, Your data, Clustering, Other):
  - **Update from Stash**: the same as fetch.bat, with progress and log. New data loads automatically when it finishes (then press Re-cluster). Only markers whose preview may have changed are processed again; tag edits take seconds.
  - **External player**: adds a button next to "Stash ↗". "One player" shows one player; "Choose each time" lets you pick. Infuse (8.4.7 or later), Stashy (`stashy://scene/<scene id>?t=<seconds>`; needs a Stashy build with deep links) and PotPlayer start at the marker time; others start at the beginning (or where the player last stopped).
  - **Tag editing (writes to Stash)**: off by default. Tag edits made one marker at a time (Add tag and tap-to-remove in marker details, Copy tags in battles) show at once and are gathered per marker on the PC (`cache/tag_pending.json`): each new edit of the marker restarts a short wait, and when it ends they are written to Stash together in the background (one read, one write). Undo in the toast takes that one edit out before Stash sees it; later, Settings → Recent edits undoes it. Other pages can be opened meanwhile, and an edit held when the server stops is written at the next start. While a fetch runs, held edits wait for it. When on: **Add tag** in marker details (type to narrow all tags in Stash by name and alias; most used first, up to 15), tap-to-remove on marker tags, **Tag all** (an Auto cluster, only the filtered markers when a filter is on, or every Custom member; up to 2000 at a time, with a confirmation showing how many change, already have it, or are skipped as deleted), and saving in Missing tags. Markers that already have the tag are not sent to Stash and not logged. Every edit is logged in `cache/tag_edits.json` (last 200); Settings → Recent edits lists the last 30 with Undo, which reverts only the markers that edit actually changed. The primary tag is never changed. Edits are refused while a fetch is running. Press Re-cluster to use new tags.
  - **Clustering** (folded): the values, **Exclude blank previews** (markers with black or "Pending Generate" previews are left out; "Pending Generate" ones are fetched again on every fetch until Stash has generated them; **Fetch blank previews again** retries the black ones after generating them in Stash, the same as `fetch.bat --redo-blank`), **Flip-invariant clustering** (with **Make flip vectors** the first time), **Image model**, **Image neighbor check** ("Run check" shows how often the 10 nearest markers by image share the primary tag, compared with 10 random markers; "other videos" leaves out the same video and is the more honest number) and the last run's timings.
  - **Restart server**: needed only after replacing the program files (works when started with serve.bat or serve.command).
- **Remembered filters**: every page keeps its filters, sort orders, options and open tab per device (browser storage) and restores them after a reload. Links with their own filter still win.
- After changing tags or settings, **Re-cluster** (top right) gets a dot. Image vectors are not rebuilt, so it takes seconds to tens of seconds.

Ignored tags and settings are saved automatically.

## How it works

1. Markers are read from Stash (time, marker tags, scene tags, preview URL).
2. One frame each is taken at the start and at 15% of the webp preview, turned into vectors with CLIP (ViT-B-32 / LAION), and averaged. Markers without a webp use their screenshot.
   For Auto and for Sprite search from examples, these vectors are then mapped into a space tuned on
   hand-sorted examples (`tuned_space.npz`, fixed numbers shipped with the program), so pictures that look
   alike to a person come closer. Look (words) always uses plain CLIP. Delete `tuned_space.npz` to go back
   to plain CLIP; with another image model it is not used.
3. Tags become TF-IDF vectors, leaving out ignored and rarely used tags.
4. Image, marker tags and scene tags are combined with weights and grouped: each marker is linked to the markers most
   like it and the links are split into groups.

### fetch options (advanced)

`fetch.bat` passes options through. In a command prompt, for example:

```bat
fetch.bat --positions 0.5
```

| Option | Default | Meaning |
|---|---|---|
| `--positions` | `0,0.15` | Which webp frames to use (fractions from the start, comma-separated). Their vectors are averaged |
| `--device` | `auto` | Uses an NVIDIA GPU if present (needs the CUDA build of PyTorch: answer Y in setup) |
| `--workers` | 8 | Parallel downloads |
| `--limit` | 0 | Process only the first N (for testing) |
| `--redo-blank` | – | Fetch markers judged blank again |
| `--flips` | – | Also build mirror / vertical flip / 180° vectors (for Flip-invariant). After one run, later fetches add them for new markers automatically |

Changing the model or frame positions rebuilds all vectors (1.40 moved the default frames from 30% / 60% to the start / 15%, so the first fetch after updating rebuilds every marker's vector and takes about as long as the first fetch did). A fetch that finds no changes leaves `markers.json` untouched, so nothing reloads. Sprite vectorizing loads the image model only when a scene actually needs vectors, and rewrites its index only when something changed.

## Treating flipped images as the same (Flip-invariant)

Treats shots that are the same except mirrored or upside down as one image.

1. In a command prompt in the folder, run `fetch.bat --flips` once (or Settings → Clustering → Make flip vectors). It builds flip vectors for every marker, so it takes longer than the first import.
2. For Auto, turn on "Flip-invariant clustering" in Settings → Clustering and Re-cluster.
3. For Custom, tick "Flip-invariant". It is saved per Custom cluster.

Image neighbor check gets a "+ Flips" column so you can see whether flips improve the neighbors.

## Switching image models

Vectors are stored per model in `cache/models/<model>/`. Settings → "Image model" switches to any model you have built (press Re-cluster after switching).

- To build vectors for another model, choose it under "Build vectors for another model" and press "Build". Progress shows under Update from Stash; you can keep using the current model meanwhile.
- fetch saves the frames taken from the webp previews in `cache/frames/` (roughly 300 MB for 4000 markers), so further models need no downloads from Stash, only computing. Markers imported before this version have no saved frames and are downloaded once more.
- On a CPU, ViT-L-14 should take roughly 15–20× as long as ViT-B-32 (it downloads about 1.7 GB the first time). Flip vectors (+ flips) take about 4× more on top.
- "Update from Stash" in the UI updates only the selected model. To add new markers to another model, press "Build" for it again (changes only).
- With fetch.bat: `fetch.bat --model ViT-L-14 --pretrained laion2b_s32b_b82k`

## Sprite search prep (vectorizing sprites)

Prepares searching your videos for scenes like a cluster. Each frame of the sprites Stash generated (thumbnail grids covering whole videos) becomes a vector. Open it from Settings → Search preparation → Sprite search prep, or `http://PC:8766/sprites`.

1. "Update from Stash" imports the scene list from Stash (seconds).
2. Filters (not done / done / no sprite, marker count, play count, last played, text) and sort order (added, last played, play count, marker count, O count, rating, duration) decide what goes first.
3. "Vectorize the top N scenes" processes that many from the top of the list. The frame count and estimated time are shown before you start. Stopping keeps finished scenes.

- Each frame's time comes from the VTT file, so sprites made with different settings over time are handled correctly.
- The image model is the one selected in Settings → "Image model" (it must match the clusters).
- The selector left of "Start" decides what to do with done scenes in the list:
  - **Skip done** (default): skips them. Running with the default "Not done" list never redoes earlier scenes.
  - **Re-check done**: fetches the VTT again and redoes only scenes whose sprite changed (seconds if nothing changed). Useful after regenerating sprites in Stash.
  - **Redo done**: redoes them even if unchanged.
- To redo one scene, tap its row and press "Redo this scene" ("Vectorize this scene" if not done).
- "No sprite" scenes had no sprite. Generate sprites in Stash and include them again.
- Scenes deleted in Stash drop out of Sprite search once the scene list is updated (Update from Stash here, or by itself with the Stash plugin), and their sprite vectors are deleted then: the video is gone, so they are of no use. Not while vectorizing runs (next time), and not when more than a third of the vectorized scenes would go at once (e.g. a library Stash can't reach for a while): those are only left out of search.
- When Stash runs on the same PC, the sprite images are read straight from Stash's generated folder (Stash tells where it is), not downloaded; only the small VTT files go over the network. A file that isn't there is downloaded as before, and the end of the log says how many came from each. Stash in Docker or on another path: set `STASH_GENERATED` in settings.bat / settings.sh to the generated folder as this PC sees it (`off` to always download).
- The time estimate starts from a guess (35 frames per second) and is updated from real runs. At the end of a run the log shows where the time went (download, read from Stash's folder, decode + crop, preprocess, model, save), so you can see whether the network, the CPU or the graphics card is the slow part.
- A scene that already has vectors keeps them when Stash doesn't answer (network error, sprites being regenerated); only scenes without vectors are marked as having no sprite. If the graphics card runs out of memory, the batch is halved and the scene tried again.
- Stored in `cache/sprites/<model>/v/`, about 10 MB per 10,000 frames. For searching, the same vectors are also kept in one file (`pack_v.bin`, `pack_t.bin`, `pack.json` next to `v/`), so search reads one file instead of one per scene: the same size again on disk. It is made on the first search after updating, added to as scenes are vectorized, written anew when a scene is redone, and rebuilt from `v/` by itself if it goes missing or doesn't match. Backups leave it out.
- Play count and last played need a fairly recent Stash; if unavailable, those items are hidden.
- **CPU and schedule** (Settings → Search → Background work): every sprite and semantic search run (prep pages, new
  scenes, the schedule) uses low priority and at most the chosen number of CPU cores (1, 2, 4, half or all; 2 by default).
  **Run by itself** works **At night** between the hours you choose (on the PC's clock, whatever the time zone of the
  phone you use) or **When this PC is idle** (no mouse or keyboard for 5–60 minutes; Windows and Mac). It does the
  sprites not vectorized yet a few scenes at a time (5–50, then a short pause; scenes marked "No sprite" are tried again
  a week later, after all the others), and updates semantic search for new and
  changed scenes once a day on one core (once it has been built). When its time is over it stops between steps and goes on next time. With a GPU the image model runs there, so the CPU setting matters less. On this page, **Full power** (the
  selector next to Start, remembered on the device) runs at normal priority on every core, as before.

## Finding similar moments in videos (Sprite search)

Languages: **Look** (words matched against the pictures) works in English. **Text** (titles and details by meaning) works in the language of the text model built in Semantic search prep (English, German or Japanese models; TF-IDF for any language); the box shows the language and model in use.


Searches all vectorized sprite frames for frames like a cluster, and lists matching stretches with timestamps.

- Open it with "Search sprites" on an Auto cluster or on the Custom tab.
- The filter narrows results by performer, title, studio or file name. Tap a result to see performers; tap a name to filter by them.
- **Average**: frames close to what the members share / **Any**: frames close to any one member. Use Any for clusters mixing different looks.
- **Flip-invariant**: treats mirrored or upside-down frames as the same (needs flip vectors).
- **Hide videos already in the cluster**: leaves out videos that have member markers, to find new moments.
- Adjacent similar frames in a video are merged into one stretch (e.g. 12:30–14:00), at most 3 per video.
- Tap a result for "Stash ↗" and the external player button. Both play from the best frame in the stretch.
- Only scenes vectorized on the Sprite search prep page are searched.
- **Multiplying in text**: text in the "Text" box is compared by meaning with each scene's title and details (Semantic search prep vectors; the most recently built neural model is used) and multiplied with the image score (score = image × text). Cards show the breakdown, e.g. "0.42 = img 0.80 × text 0.53". Text strength (Light / Normal / Strong) sets how much text counts. Scenes with neither title nor details drop out.
- **Without a cluster**: tap the cluster button at the top to search without cluster images. With text, scenes are ordered by text closeness; with only a filter, newest added first; one entry (a middle frame) per scene. Tap again to bring the cluster back.
- ☰ → **Sprite search** opens it without a cluster. The **Look** box takes words matched against the pictures themselves (e.g. "a person wearing lingerie"; add `-words` to push something away), alone or with examples.
- **Similar moments** (marker details) opens it with one marker as the example.
- **Refine**: ○ on result cards (any page), then **Refine search**: the picked frames join the examples (their sprite vectors, up to 64) and the search runs again, without making markers or changing Custom clusters. **Remove n added examples** goes back. Lasts only while the page is open.
- **Paging and memory**: the server keeps the last 4 searches' results in memory (key: examples, filters, text, data versions), so further pages and repeats are quick ("cached" in the status line); a server restart or any data change clears them. Filters are applied before scoring, so a narrow filter makes the search much faster.
- While a sprite vectorizing job runs, searches keep using the index loaded before it started; newly vectorized scenes show up once the job finishes.

## Scenes

A grid of whole scenes. Open it from the page menu (☰, at the top of every page). It uses the scene list from **Update from Stash** (shared with the Sprite search prep page).

- Filter by text (title, studio code, studio, performers, scene tags, file name, and the tags of the scene's markers), performer group, Show (with / without markers, rated, organized) and Custom cluster (scenes with a marker in it).
- Sort by release date, updated date, date added, title, rating, marker count, best marker rating, total marker rating (its rated markers' ratings added up), marker losses, length, plays, O count or random (a new order each time it is chosen).
- Tap a scene for details: Stash, player, sprite frames, performers and tags (tap to filter), dates, and its markers. A marker opens its details on the main page; **Wall ↗** lists only that scene's markers there.
- In scene details, tap the picture to play the scene's preview (Stash's short video); the speaker turns its sound on; ‹ › step through the list as filtered and sorted.
- **Gem hunt** (scene details): the scene's preview against others from the list as filtered now, leaving out scenes that have markers. The one you tap stays, the other is let go; nothing is rated. Scenes not shown before come first, then the ones shown longest ago (`cache/scene_hunt.json`); scenes whose preview can't be played are skipped for a week. Useful for looking through scenes that have no markers yet, e.g. filtered by a performer group made in Performers → Custom (Scenes 1 to 1, Select all, Save).
- Screenshots are shrunk to 480 px and kept in `cache/shots/`.

## Feedback (👍 👎 and comments)

👍 Liked (worth coming back to) and 👎 Disliked (not wanted, to clear out later) for markers, scenes and performers, plus comments: as many as you like, each with its time. In marker details they sit in the row above the title, in scene details in the row with the title, in performer details in the row at the top (sound, 👍 👎, 💬); in the battles and Scene Gem hunt, 👍 👎 next to the sound button and 💬 on the second line. A comment alone also puts an item on the list, with no thumb. Never a vote. The page menu (☰) → **Feedback** lists everything, latest activity first, filtered by thumb or comments-only, by markers, scenes or performers, and by text (title, scene, performers and the comments). Comments are also searched by the filter boxes of Wall, the cluster tabs, Scenes and Performers (with the box's option on All). Drag an item by its grip to move it: the list keeps that order (new items come in at the top), and **Latest first** goes back to latest activity first. Saved in `cache/likes.json`.

## Performers

A separate page to sort performers, find similar ones and group them. Open it from the page menu (☰), or `http://PC:8766/performers`. First press "Update from Stash" (top right) to import performers and their scenes from Stash (seconds).

Performer **aliases** set in Stash are read with the performer list (Update from Stash on this page) and count in every filter box: a performer's alias finds their markers on Wall / Auto / Custom, their scenes on the Scenes page and the performer on this page; performer details list them under "Aliases · n" (folded; tap to open).

No height/weight profile data is used; performers are compared in views built from their scenes and markers.

| View | Contents |
|---|---|
| Scene tags | Tag profile of their scenes |
| Marker tags | How often each tag appears on their markers |
| Studios | Which studios they appear for |
| Look (off for now) | Appearance: the mean of marker images in their scenes (moments you picked) and the mean of all sprite frames (whole scenes), mixed at the set ratio. Only one is used if only one exists |
| Text | Mean of their scenes' titles and details (if Semantic search prep vectors exist; the most recently built neural model is used) |

- Scenes with several performers are shared out by headcount (half each for two).
- When comparing two performers, views only one of them has are skipped; the average uses the views both have.
- **Compare by**: Mix (all views, weighted) or a single view.
- **Mix weights**: the weight of each view in Mix (0 = off). Saved. Results update when you let go of a slider.
- "Markers (n)" in performer details opens Auto filtered to that performer.
- **List**: sort by scenes, markers, O count, rating or name; filter rated / unrated / favorites. Tap for similar performers (with per-view closeness in Mix). Tap one of them to keep exploring (Back returns).
- **Discover**: unrated performers close to those rated at or above a chosen rating. "like …" names the closest rated one.
- **Groups**: groups by closeness. Another Compare by gives another grouping, so one performer can be in different groups per view. "Also close" lists non-members who are close. Pairs that share only a few views (e.g. just the studio) count for less here. The result is saved until the data changes, so going back to the same settings (even after a restart), or changing only Min size, is quick. While the page isn't in use, the server refreshes the last-used grouping in the background about once an hour, when the data has changed.
- **Use as filter** (on each group): saves the members as a performer set (fixed at that moment). "Edit" loads it into the Custom tab for adjusting.
- **Custom**: build your own group starting from one performer, the same way as Custom for markers.
  - In performer details, the same row as in marker details: pick the group (**New group** or a saved one), **Add to group** / **Remove from group**, **View** → **Suggestions** (Custom tab) or **Marker ranking** (Wall filtered by the group).
  - Tap ○ on a suggestion to add to Members; "n selected · Update suggestions" searches again.
  - Switch Average (close to what members share) / Any (close to any one member), and Unrated only.
  - Name it and Save; it can then be used as a performer filter. Changes to a saved group save automatically.
- **Filtering by performer set**: "All performers" next to the Auto filter, the Custom suggestion filter and the Sprite search filter. Choosing a saved set shows only markers / scenes with any member. Works together with the text filter (AND). Matching uses performer IDs, so similarly named people don't match.
- Rebuilt marker or text vectors are picked up automatically next time you open the page.

Performers page additions: the list sorts by **Best marker rating**, **Marker rating: total** (their rated markers' ratings added up), **Rated markers**, **Scene rating (avg)** (Stash ratings of their scenes, from the scene list), **Gem score**, **Marker losses** and **Random** as well. Gem score is rarity-weighted quality (0–100): quality = 70 % the best three marker ratings (missing ones count as 40) + 30 % the average rating of their rated scenes; times (0.6 + 0.4 × density), density = rated markers per scene (3 per scene is full); times (0.6 + 0.4 × rarity), rarity = 1 / (1 + log2 scenes), so a performer with few scenes but many good markers ranks above one with many scenes. The details show, per division with their markers, a badge with the best place of their markers there (as marker details show a marker's place; places as the divisions were last opened on the main page; a tap opens the division at that marker), and have **Scenes (N)** (the Scenes page filtered by the name) and **Battle** (winner stays on between all of this performer's markers, rated or not, in random order; the winner goes on to the rating battle). Similarity now has **Marker tags** next to **Scene tags**: how often each tag appears on the performer's markers (TF-IDF like scene tags, discounted by headcount; Hidden and deleted markers and ignored tags don't count). Its weight in Mix is set like the others (default 1). **Look** (similarity by marker images and sprite frames) is turned off for now (`LOOK_ON` in performers.py): it was heavy and its results doubtful.

## Semantic search prep (text vectors)

A separate page to search scene titles and details by meaning, and to find scenes with similar text. It is independent of marker clustering. Open it from Settings → Search preparation → Semantic search prep, or `http://PC:8766/text`.

- **Models**, grouped by language in the selector:

  | Language | Model | Notes |
  |---|---|---|
  | English | BGE base (`BAAI/bge-base-en-v1.5`) | Balanced. About 440 MB |
  | English | MiniLM L6 (`sentence-transformers/all-MiniLM-L6-v2`) | Fastest. About 90 MB |
  | German | Cross EN-DE RoBERTa (`T-Systems-onsite/cross-en-de-roberta-sentence-transformer`) | German and English in one space. About 1.1 GB |
  | German | mxbai embed DE large (`mixedbread-ai/deepset-mxbai-embed-de-large-v1`) | Best for German, slower. About 1 GB |
  | Japanese | Ruri v3 30m / 130m / 310m (`cl-nagoya/ruri-v3-*`) | Japanese only |
  | Any | TF-IDF | Closer when more character n-grams match. No extra install |

  Sizes are approximate download sizes.
- **Preparing the neural models**: run `setup_text.bat` (Mac: `setup_text.command`) once, then press Restart server. The first Build of each model downloads it.
- **Build / Update**: imports all scene titles and details from Stash and vectorizes them. Later runs process only scenes whose text changed. Long details are split every 1000 characters and averaged.
- **Which model other pages use**: Sprite search, Missing tags and Performers use the most recently built neural model, or TF-IDF if none. The info line on the page says which. Build (or Update) the model you want them to use last.
- **Title / Details / Both**: which text to compare. Both averages when both exist.
- **Search**: scenes whose text is close in meaning to what you type. Tap a scene and "Similar" for scenes with similar text.
- **Check**: how often the 10 nearest scenes by text share the studio, a performer or tags, compared with random. Useful for comparing models.
- From the command line: `.venv\Scripts\python text_embed.py build --model en-bge-base`

## Missing tags

Tags tab → **Missing tags ↗**: choose the tags to add first (up to 3), then get the markers (or scenes: switch at the top right) that probably need them, and add the tags to the ones you pick in one go.

- Nothing is cut off: every marker (or scene) that lacks a chosen tag is listed, and the page's filters narrow the list. The reasons only decide the order; items without any reason come last.
- × on a thumbnail = "not needed" (↺ takes it back). **Rest not needed** marks the shown suggestions you didn't select. With something selected and Tag editing on, the button becomes **Save N, rest not needed**: it saves the selected and marks the other shown ones in one step (one Undo reverses both). Use it instead of Save followed by Rest not needed, because after Save the saved items leave the list and new ones move up into view. "Not needed" ones are remembered per target and tag combination: **Hide not needed** leaves them out, **Show not needed** shows them dimmed so you can take one back. ✕ never saves tags, and the selection stays: changing the sort, weights, filters or Hide / Show keeps every selected item that is still listed (one filtered out of the list is unselected, so Save only touches what is on the screen). Changing the tags to add or the target clears the selection.
- Suggestions are ranked by how likely they need the tag (the % on each thumbnail; ties: higher rating first). Evidence for a marker without the tag: its scene has it; other markers of the scene have it (stronger the larger their share); it has a tag that markers usually have together with it (e.g. "has Cosplay (45%)": 45 % of Cosplay markers have the tag, clearly more than markers overall); its scene has such a tag. For a scene: some of its markers have it (by their share); it has a scene tag, or a marker with a tag, that usually comes with it. Pieces of evidence add up. Each suggestion shows its reasons. Image similarity is not used.
- **Weights** (button): a slider for each kind of reason. Markers: *On the scene* (60 %), *Other markers of the scene* (70 % when all of them have the tag, about a third of it for one), *Tags together* (multiplies the measured share, 100 %), *More tags together* (the 2nd and 3rd such tags also count at this share, off), *Rare pairs count more* (a tag that comes with it many times more often than usual counts more, up to double at 16x; off). Scenes: *Its markers* (80 % when all of them have it, half for one) and the same "together" sliders. Remembered per target; **Reset** puts back.
- **Text** box (under the tags): words describing the scene, like Sprite search's text box. Every scene's title and details (Semantic search prep vectors, best built model) are compared with the words, and the list is sorted by tag evidence × text closeness (strength Light / Normal / Strong). It only sorts: nothing is dropped, and scenes without text vectors sit in the middle. A marker uses its scene's text. The first search after starting the server loads the text model (a few seconds).
- With several tags, an item must need every tag it lacks: one tag without a reason drops it.
- Saving re-reads each item's tags from Stash first: items that already have a tag (also when it was added elsewhere in the meantime) are skipped, not written again, and are not part of the undo.
- Tap a thumbnail to select it; **Save** adds the tags in Stash (needs Settings → Tag editing). Each tag is one entry in the tag edit log, so it can be undone (also from the toast right after saving).
- **Filters** (button): the Wall tab's filters (text, performer group, rated / unrated / performers edited, Custom cluster; for scenes: text, performer group, rated / unrated, Custom cluster) narrow the suggestions (the text filter looks in titles, file names, performers and tags). The tags chosen at the top stay the tags to add. Remembered per target on this device.
- Ignored tags are never used as evidence (they are shown last and dimmed in the tag list, and can still be added).
- Scenes need the scene list (Scenes → Update from Stash); a list from before 1.16.0 needs one more update (for the tag ids).

## Look performers up on the web

Settings → **Web search**: add sites to look things up on, for example to read about works you don't have. Each site is a name, an address with `{name}` where the words go (the field turns red without it, and it isn't saved), and an encoding: UTF-8 suits nearly every site; an older site that finds nothing or shows garbled text may want another one (EUC-JP or Shift_JIS for some Japanese sites; GBK, Big5, EUC-KR, Windows-1251 and Latin-1 are also there). Then a 🔍 shows by performer names in marker details (by the performers from Stash), scene details and performer details. Its menu first asks what to look up: Performer, Title (the scene's), Studio code or Studio, whichever the details have (performer details: the performer only), then the performer if there are several (‹ goes back), then the site. Steps with only one choice are skipped, so one performer, nothing else and one site opens the site at once. Marker Clusters puts the name into the address in that encoding and sends the window on to the site; it opens in a window of its own on a computer, a new tab on a phone. The sites are kept in `cache/plinks.json`; nothing is sent anywhere until you tap one.

## Identify performers by face (Visage)

Settings → **Face recognition (Visage)**: LocalVisage (this PC), Visage's own server, or the Visage cloud on Hugging Face (frames are sent there; matches are StashDB ids, linked to your performers by their StashDB id). "Test connection" checks the backend has `multiple_image_search`.

Marker details → Performers → **👤 Identify** grabs frames with ffmpeg and asks the backend in steps, stopping when one of the scene's performers is found: 5 frames in the marker (end, or 20 s) → 3 + 3 frames up to 60 s around it (reference only) → a frame every 2 s in the marker (max 20). Tap a person to add or remove them from the marker's performers (saved only in Marker Clusters), or "Use only these". People not in your Stash are shown but can't be added.

## Thumbnail videos (Play rated)

With **Play rated** on, rated markers on the Wall tab play a tiny video. For that Marker Clusters makes a video of each rated marker: 15 s from the marker time, cut from the original video with ffmpeg, shorter side 240 px (426×240 for 16:9), 15 fps, no sound, "faststart". Greyed-out markers (see Losses) get none, and theirs is deleted. When a marker gets (or changes) a rating it is queued, and they are made one at a time in the background at a lower CPU priority (Settings → Thumbnail videos shows progress; "Make for all rated markers" queues the rest). Until one is made, Stash's preview video is used for that thumbnail. Marker details and battles always use Stash's previews. They are kept in `cache/mcprev` (about 3 GB at most, oldest first out); when the size settings change in an update, they are made again.

How many play at once is set per device (Settings → Thumbnail videos → Play rated on this device), because phones differ a lot in how many videos they can decode at the same time:
- **Whole page**: every rated marker on the page at once.
- **On screen**: only those on screen, at most 18 (4 with Large); the rest are let go of.
- **Auto** (default): whole page, but if a quarter of a page's videos still haven't started after 8 and 16 seconds, that device switches itself to On screen and remembers it (choosing Auto again resets it).

Videos rather than animated webp images: a video is decoded as it plays and keeps only a few frames, an animated image keeps decoded frames in the page's own memory, and with many of them iPhones reloaded the page.

## Backup and restore

Settings → **Backup**:

- **Backup folder on the PC**: the full path of a folder on the PC (another drive, a NAS share or a synced folder is safest; it is created if needed and checked for writing). Saved backups, the automatic ones at server start and the "before restore" ones go there; empty = the program's own `backups` folder. If the folder isn't available at start (a drive not connected), the program's folder is used for that time. Backups already in the program's folder still show in the list.
- **Save on the PC → Data / Full**: made in the background in the backup folder, with no download (use this for full backups, which can be too large to download to a phone). Progress and the saved path show under the buttons, and the backup is listed under "Backups on the PC".
- **Download → Data** (small): settings, Custom clusters, the Auto clusters, marker ratings (shown and hand-given) and performers, battle results and losses, Missing tags "not needed" marks, tag edit log, performer groups, automation / face recognition / password settings, and `settings.bat` / `settings.sh` (contains the Stash API key: keep the file private).
- **Download → Full** (large): also markers, image vectors, thumbnails, sprite and text vectors, performer data, so nothing has to be rebuilt. Downloaded previews, clips and saved frames are left out (they come back from Stash).
- **Restore from a file…**: puts a backup back. The files it replaces are kept in `backups/before-restore-<time>/`. Restart the server afterwards.
- A backup of your data is made in the program's `backups` folder each time the server starts (the last 10 are kept). "Backups on the PC" lists them for download or restore.
- From the command line: `marker_cluster.py backup [--full]`, `marker_cluster.py restore <zip>` (stop the server first).

## Access and password

- The server accepts connections only from this PC, private networks (home LAN) and Tailscale (100.64.0.0/10). Others get 403. `serve --any-source` turns this off (not recommended).
- **Access password** (Settings): off by default. When set, each device enters it once on a sign-in page and is remembered with a cookie (about 400 days). Settings lists the devices (last visit, address) for renaming or signing out. Changing the password signs out every other device.
- This PC itself (127.0.0.1, or its own addresses such as its Tailscale address) never needs the password, so a forgotten password can be changed or removed from the PC. Deleting `cache/auth.json` also removes it.
- The password is stored only as a salted PBKDF2 hash, and devices only as a hash of their cookie. After 5 wrong tries, sign-in waits 30 s (doubling up to 15 min).
- Over Tailscale the traffic is encrypted. On the plain home network it is HTTP, so the password crosses the Wi-Fi unencrypted once at sign-in. Don't forward the port to the internet.
- The iPhone home-screen app keeps its own cookies, so it signs in separately from Safari.

## Markers deleted in Stash

Markers that have disappeared from Stash at fetch time are kept here as "deleted", with their vectors and thumbnails. They are still used for clustering and search and show "Deleted" on the thumbnail. Since they are gone from Stash, details have no "Stash ↗".

## Port

Marker Clusters listens on port 8766 (up to 1.14.3 it was 8765, which other programs also use). To use another port, set `MC_PORT` in settings.bat / settings.sh, and the same address in the Stash plugin's settings. If the port is taken, serve says which program has it.

## Ignored tags and several open pages

A page sends only the changes to the ignored tags (this one added, that one removed), and gets the full list back; clustering and similar-marker search use the list kept on the PC. So a Marker Clusters page left open in another tab (or opened before an update) can't put an older list back. A page from before 1.27.2 that tries to save the whole list is refused with a message to reload it.

## When the phone browser reloads the page

If the iPhone's browser kills the page (usually for memory) it reloads without warning. Marker Clusters notices this on the next load, shows what was on screen (tab, page, pictures, how many animating) and appends it to `cache/client.log` on the PC. Clearing the browser cache does not help with this: the cache is on storage, not in memory.

## Notes

- **Too high a scene tag share makes markers group by source video.** Ignoring scene tags unrelated to content (quality, performer names and the like) on the Tags tab is recommended.
- Depending on the Stash version, fetch may hit GraphQL errors. If so, keep the error message for troubleshooting.
