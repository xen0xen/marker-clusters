# Marker Clusters for Stash

Narrow a big [Stash](https://github.com/stashapp/stash) library down before you watch anything. Marker Clusters groups your
scene markers by what is actually on screen, finds similar moments in videos that have no markers yet, and plays from the
right second. It runs on your Windows PC or Mac, next to Stash, and is made to be used from a phone browser.

## What it does

- **Groups markers by look** (CLIP image vectors in a space tuned on hand-sorted examples, optionally mixed with tags), plus your own groups built from examples.
- **Sprite search**: finds similar moments anywhere in your videos from example images, or from words that describe the picture.
- **Ratings per marker**, by hand or through head-to-head rating battles, and rankings within one kind of shot.
- **Scenes and performers**: scene details with every sprite frame, performer groups, face identification through Visage.
- **Feedback**: 👍 / 👎 and comments on markers and scenes, to come back to or clear out later.
- **Read-only by default**: Stash data is only read unless you turn on tag editing. Everything runs on your own computer.

## Requirements

- Stash with scene markers (sprites are needed for Sprite search)
- Windows or macOS with Python 3.12 (3.10 or later)
- A few GB of disk for PyTorch and the image model; an NVIDIA GPU or Apple silicon makes vectorizing much faster

## Install (Windows)

1. Download `marker-cluster-<version>-windows-dist.zip` from [Releases](https://github.com/xen0xen/marker-clusters/releases)
   and put its `marker-cluster` folder somewhere like `C:\marker-cluster`.
2. Install [Python 3.12](https://www.python.org/downloads/windows/) and tick **Add python.exe to PATH**.
3. Double-click **setup.bat** (several minutes; it asks about the GPU if you have an NVIDIA card).
4. Edit **settings.bat**: `STASH_URL` (default `http://localhost:9999`) and `STASH_API_KEY` (only if Stash has a password).
5. Double-click **fetch_test.bat** to import 100 markers as a check (the first run downloads the image model, about
   600 MB), then **fetch.bat** to import all markers. Closing it midway keeps what is done; running it again continues.
6. Double-click **serve.bat** and keep its window open. Allow **Private networks** if Windows asks. Open
   `http://127.0.0.1:8766` on the PC, or the phone address the window shows (e.g. `http://192.168.x.x:8766`).
7. The **Auto** tab groups your markers on first open. Tap a thumbnail, then **Stash ↗** to play from that time.

**macOS**: use the `-mac-dist.zip` and the `.command` scripts in place of the `.bat` files. Run
`xattr -dr com.apple.quarantine ~/marker-cluster` once so macOS lets the scripts run.
[Details](docs/GUIDE.md#macos).

## Get Sprite search ready

Sprite search looks through every frame of the sprites Stash made for your videos, so those frames are vectorized first.
Stash must have generated sprites (Stash → Settings → Tasks → Generate, with Sprites ticked).

1. Open ☰ → **Sprite search prep** and press **Update** to read the scene list from Stash.
2. Set **Vectorize the top** to about 20 and press **Start**. The page shows the speed and an estimate for the rest.
3. Vectorize the rest (raise the number and Start again). A large library takes hours: overnight is a good time.
   Stopping keeps finished scenes; the next Start continues.
4. Open ☰ → **Sprite search** and either type what should be in the picture in **Look**
   (e.g. `a person wearing lingerie`), or start from examples: **Sprite search ↗** on an Auto group, or
   **Similar moments** in a marker's details.

## Use it from anywhere

The phone needs only a browser. At home use the same Wi-Fi (the PC's network profile must be **Private**); away from home
use [Tailscale](https://tailscale.com) on both devices and open the PC's Tailscale name. Add the page to the Home Screen.

Recommended: copy `stash-plugin/marker-clusters` into Stash's `plugins` folder so new and changed markers come in by
themselves ([details](docs/GUIDE.md#4-recommended-the-stash-plugin)).

## Update

Copy the files from the `-update.zip` over your `marker-cluster` folder (your settings are not in it), then press
Settings → **Restart server** and reload the page.

## More

- Press **?** in the app for the illustrated help, screen by screen.
- [docs/GUIDE.md](docs/GUIDE.md): the full guide (setup in detail, search preparation, models, options, access and password,
  backup, troubleshooting).

## License

MIT. Icons from [Tabler Icons](https://tabler.io/icons) (MIT, see `LICENSE-tabler-icons.txt`).
