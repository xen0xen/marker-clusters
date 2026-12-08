"""Backup and restore of Marker Clusters' own data.

Two sizes:
  data    your settings and everything you made here: settings, Custom clusters, marker ratings and
          performers, battle results, tag edit log, performer groups, Missing tags dismissals, the Auto clusters
          (models/<model>/result.json), automation / face recognition / password settings, Feedback,
          Divisions, Gone records, web search links, the Stash connection (cache/connection.json) and
          settings.bat / settings.sh (Stash address and API key). Small. Holds the API key: keep it private.
  full    data + what takes long to rebuild: markers, image vectors, thumbnails, sprite and text vectors,
          performer data. Large. (Downloaded previews, clips and saved frames are left out: they come
          back from Stash by themselves.)

Inside the zip: manifest.json, cache/<path>, program/<settings file>.
A restore puts the files back and keeps the files it replaced in backups/before-restore-<time>/.
The server should be restarted afterwards.
"""
import json
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

DATA_FILES = ["ui_state.json", "sets.json", "marker_meta.json", "tag_edits.json", "auto.json", "visage.json", "pairing.json", "battles.json", "losses.json",
              "auth.json", "performers/sets.json",
              "connection.json",   # Stash address and API key from the setup page (1.47+; settings.bat is the older place)
              "likes.json",        # Feedback: 👍 / 👎 and comments
              "bookmarks.json",    # Divisions: filters, ladders, bouts (and reset ones kept aside)
              "plinks.json",       # Settings → Web search links
              "scene_hunt.json"]   # Scene Gem hunt: when each scene was last shown
# Folders that are your own records, in both sizes. Gone keeps what is left of deleted scenes and performers (their
# details, your notes, look summaries, stills): it cannot be had from Stash again.
DATA_DIRS = ["gone"]
PROGRAM_FILES = ["settings.bat", "settings.sh"]
FULL_FILES = ["markers.json", "blank.json", "frames.json", "performers/data.json", "sprites/scenes.json"]
FULL_DIRS = ["models", "thumbs", "sprites", "text"]
SKIP_NAMES = {"build.lock", "fetch.lock"}
SKIP_SUFFIX = (".tmp", ".lock", ".part.mp4")
KEEP_AUTO = 10


def _cache_files(root: Path, full: bool):
    out = [f for f in DATA_FILES if (root / f).is_file()]
    for d in DATA_DIRS:
        for p in sorted((root / d).rglob("*")) if (root / d).is_dir() else []:
            if p.is_file() and p.name not in SKIP_NAMES and not p.name.endswith(SKIP_SUFFIX):
                out.append(p.relative_to(root).as_posix())
    # the Auto clusters (small; battles prefer opponents from the same cluster, so keep them with the data)
    out += [p.relative_to(root).as_posix() for p in sorted((root / "models").glob("*/result.json"))] if (root / "models").is_dir() else []
    if full:
        out += [f for f in FULL_FILES if (root / f).is_file()]
        for d in FULL_DIRS:
            for p in sorted((root / d).rglob("*")) if (root / d).is_dir() else []:
                if p.is_file() and p.name not in SKIP_NAMES and not p.name.endswith(SKIP_SUFFIX) \
                        and not p.name.startswith(("queue", "pack_", "pack.json", "tuned_")):   # copies rebuilt by themselves
                    out.append(p.relative_to(root).as_posix())
    return sorted(set(out))


def make(root: Path, here: Path, version: str, full=False, out_dir: Path | None = None, label="") -> Path:
    root, here = Path(root), Path(here)
    out_dir = Path(out_dir or here / "backups")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"marker-cluster-backup-{stamp}{'-full' if full else ''}{('-' + label) if label else ''}.zip"
    files = _cache_files(root, full)
    prog = [f for f in PROGRAM_FILES if (here / f).is_file()]
    tmp = out_dir / (name + ".part")
    with zipfile.ZipFile(tmp, "w") as z:
        for f in files:
            comp = zipfile.ZIP_STORED if f.endswith((".npz", ".jpg", ".webp")) else zipfile.ZIP_DEFLATED
            z.write(root / f, "cache/" + f, compress_type=comp)
        for f in prog:
            z.write(here / f, "program/" + f, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("manifest.json", json.dumps({"app": "marker-cluster", "version": version, "created": stamp,
                                                "full": full, "cache": len(files), "program": prog}, indent=1))
    final = out_dir / name
    tmp.replace(final)
    return final


def auto_backup(root: Path, here: Path, version: str, out_dir: Path | None = None):
    """A small backup when the server starts, in the backup folder (default <program>/backups; the 10 newest are kept)"""
    d = Path(out_dir) if out_dir else Path(here) / "backups"
    if not any((Path(root) / f).is_file() for f in DATA_FILES):
        return None
    p = make(root, here, version, full=False, out_dir=d, label="auto")
    autos = sorted(d.glob("marker-cluster-backup-*-auto.zip"))
    for old in autos[:-KEEP_AUTO]:
        old.unlink(missing_ok=True)
    return p


def _allowed(name: str):
    """Where a zip entry may go: ("cache", rel) / ("program", file) / None"""
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or len(p.parts) < 2:
        return None
    top, rel = p.parts[0], PurePosixPath(*p.parts[1:]).as_posix()
    if top == "program" and rel in PROGRAM_FILES:
        return ("program", rel)
    if top == "cache":
        if rel in DATA_FILES or rel in FULL_FILES:
            return ("cache", rel)
        if rel.split("/")[0] in FULL_DIRS + DATA_DIRS and not rel.endswith(SKIP_SUFFIX):
            return ("cache", rel)
    return None


def restore(zip_path: Path, root: Path, here: Path):
    """Put the backup's files back. Returns a summary. Raises ValueError for a zip that isn't a backup."""
    root, here = Path(root), Path(here)
    with zipfile.ZipFile(zip_path) as z:
        try:
            man = json.loads(z.read("manifest.json"))
        except KeyError:
            raise ValueError("This zip is not a Marker Clusters backup (no manifest.json).")
        if man.get("app") != "marker-cluster":
            raise ValueError("This zip is not a Marker Clusters backup.")
        entries = [(i, _allowed(i.filename)) for i in z.infolist() if not i.is_dir() and i.filename != "manifest.json"]
        skipped = [i.filename for i, a in entries if a is None]
        entries = [(i, a) for i, a in entries if a]
        keep = here / "backups" / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}"
        n = 0
        for info, (where, rel) in entries:
            dest = (root if where == "cache" else here) / rel
            if dest.exists():   # keep what is replaced
                k = keep / where / rel
                k.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, k)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".restore")
            with z.open(info) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            tmp.replace(dest)
            n += 1
    return {"restored": n, "skipped": skipped[:20], "from_version": man.get("version"), "created": man.get("created"),
            "full": bool(man.get("full")), "kept": str(keep) if keep.exists() else None}
