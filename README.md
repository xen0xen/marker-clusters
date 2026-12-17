# Marker Clusters for Stash

Narrow a big [Stash](https://github.com/stashapp/stash) library down before you watch anything. Marker Clusters groups your
scene markers by what is actually on screen, finds similar moments in videos that have no markers yet, and plays from the
right second. It runs on your Windows PC or Mac, next to Stash, and is made to be used from a phone browser.

A separate UI for Stash (not a plugin), read-only by default. Made with AI assistance (Claude); tested by hand.

## What it does

- **Groups markers by look** (CLIP image vectors in a space tuned on hand-sorted examples, optionally mixed with tags), plus your own groups built from examples.
- **Sprite search**: finds similar moments anywhere in your videos from example images, or from words that describe the picture.
- **Unlike any other**: Wall can list markers by how little else in your library looks like them, so rare shots
  (and the hidden finds among them) come to the top instead of being buried under many alike.
- **Ratings per marker**, by hand or through head-to-head rating battles, and rankings within one kind of shot.
- **Divisions**: save a Wall filter as a division with a ladder of its own: pick a challenger, climb in rounds of up to 7 bouts, take the title; champions, title defenses and a Hall of Fame.
- **Scenes and performers**: scene details with every sprite frame, performer groups, face identification through Visage.
- **Feedback**: 👍 / 👎 and comments on markers, scenes and performers, to come back to or clear out later.
- **Gone** (optional, off by default): look back at what was deleted in Stash. The details of deleted scenes, markers
  and performers (titles, performers, tags, your ratings and comments) are kept as metadata, saved only on your own
  computer; add a reason or a note to each.
- **Read-only by default**: Stash data is only read unless you turn on tag editing. Everything runs on your own computer.

## Requirements

- Stash with scene markers (sprites are needed for Sprite search)
- Windows, macOS or Linux (tried on Ubuntu 24.04; other systems at your own risk), and an internet connection during setup (Python comes with it; no separate install)
- A few GB of disk for PyTorch and the image model; an NVIDIA GPU or Apple silicon makes vectorizing much faster

## Install (Windows)

1. Download `marker-cluster-<version>-windows-dist.zip` from [Releases](https://github.com/xen0xen/marker-clusters/releases)
   and put its `marker-cluster` folder somewhere like `C:\marker-cluster`.
2. Double-click **setup.bat**. It gets its own Python (kept inside the folder), installs what it needs (several
   minutes; it asks about the GPU if you have an NVIDIA card), then starts Marker Clusters and opens the setup page in
   the browser. Allow **Private networks** if Windows asks.
3. In the setup page: enter the Stash address (usually `http://localhost:9999`) and, only if Stash has a password, its
   API key; press **Check and save**, then **Import markers**. The first import downloads the image model (about
   600 MB). When it finishes, Marker Clusters opens. Optional: **Add to Stash** adds the Stash plugin (below).
4. The **Auto** tab groups your markers on first open. Tap a thumbnail, then **Stash ↗** to play from that time.

Later, start it with **serve.bat** (keep its window open), or from Stash with the plugin: Settings → Tasks →
Plugin Tasks → Marker Clusters → **Start Marker Clusters**. Open `http://127.0.0.1:8766` on the PC, or the phone
address the window shows (e.g. `http://192.168.x.x:8766`).

**macOS**: use the `-mac-dist.zip` and the `.command` scripts in place of the `.bat` files. Run
`xattr -dr com.apple.quarantine ~/marker-cluster` once so macOS lets the scripts run.
[Details](docs/GUIDE.md#macos).

**Linux**: use the `-linux-dist.zip`; run `./setup.sh` once, then `./serve.sh`. [Details](docs/GUIDE.md#linux), and an
[example for Docker](docs/DOCKER.md).

## Get Sprite search ready

Sprite search looks through every frame of the sprites Stash made for your videos, so those frames are vectorized first.
Stash must have generated sprites (Stash → Settings → Tasks → Generate, with Sprites ticked).

1. Open ☰ → **Sprite search prep** and press **Update** to read the scene list from Stash.
2. Set **Vectorize the top** to about 20 and press **Start**. The page shows the speed and an estimate for the rest.
3. Vectorize the rest in batches. It takes a long time (with thousands of scenes, many hours on a CPU), so do it
   a few hundred scenes at a time: raise **Vectorize the top**, Start, and let each batch finish (overnight is a good
   time for a big one). Finished scenes are skipped by the next batch, and stopping keeps what is done, so the next
   Start continues where it left off. Search works on the scenes done so far. When Stash runs on the same PC,
   the sprite images are read straight from Stash's folder instead of being downloaded.
4. Open ☰ → **Sprite search** and either type what should be in the picture in **Look**, in English
   (e.g. `a person wearing lingerie`), or start from examples: **Sprite search ↗** on an Auto group, or
   **Similar moments** in a marker's details.

The **Text** box matches scene titles and details by meaning, in the language of the text model built in
☰ → Semantic search prep (English, German or Japanese models, or TF-IDF for any language); the box shows which.

**Shortest way to videos with moments like the marker you are looking at** (including videos with no markers yet):
press **Similar moments** in its details. To use several markers as the examples, press **Add to custom** on each, then
**Search sprites** in Custom.

## Use it from anywhere

The phone needs only a browser. At home use the same Wi-Fi (the PC's network profile must be **Private**); away from home
use [Tailscale](https://tailscale.com) on both devices and open the PC's Tailscale name. Add the page to the Home Screen.

Recommended: the Stash plugin starts Marker Clusters from Stash and brings new and changed markers in by themselves.
Add it with **Add to Stash** on the setup page (☰ → Settings → Stash connection opens it again), or copy
`stash-plugin/marker-clusters` into Stash's `plugins` folder ([details](docs/GUIDE.md#4-recommended-the-stash-plugin)).

## Update

Settings → **Updates** → **Update**: Marker Clusters downloads the newest release from GitHub, checks it, replaces its
program files (your settings, cache and tools stay; the old files go to `backups/`) and restarts. It checks by itself
once a day and shows a dot on the ☰ button when there is something new; turn that off under Updates if you prefer.
By hand: copy the files from the `-update.zip` over your `marker-cluster` folder, then Settings → **Restart server**.

The Stash plugin updates in Stash: Settings → Plugins → Available Plugins → **Add Source**, with
`https://raw.githubusercontent.com/xen0xen/marker-clusters/main/stash-plugin/index.yml`. Stash then lists
"Marker Clusters" and offers updates with Check for updates.

## Also here: Marker Maker, a Stash plugin

Makes scene markers while you watch, on Stash's own scene page: set the start and end with shortcuts (keys or mouse
buttons), adjust the range on the seek bar, pick the primary tag, save. Stash then generates the marker's preview.
It works without Marker Clusters, and is not part of its zips: install "Marker Maker" from the plugin source above.
[How to use it](stash-plugin/markerMaker/README.md).

## More

- Press **?** in the app for the illustrated help, screen by screen.
- [docs/GUIDE.md](docs/GUIDE.md): the full guide (setup in detail, search preparation, models, options, access and password,
  backup, troubleshooting).

## License

MIT. Icons from [Tabler Icons](https://tabler.io/icons) (MIT, see `LICENSE-tabler-icons.txt`).
