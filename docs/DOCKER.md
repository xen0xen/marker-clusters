# Running Marker Clusters in Docker (example)

The `Dockerfile` in the program folder is an **example**: there is no ready-made image and no support for container
setups. If you can, run Marker Clusters directly with `./setup.sh` and `./serve.sh` ([Linux](GUIDE.md#linux)).
It does not have to be on the same computer as Stash.

## Build and run

In the program folder (from the `-linux-dist.zip`):

```sh
docker build -t marker-clusters .

docker run -d --name marker-clusters --restart unless-stopped \
  -p 127.0.0.1:8766:8766 \
  -v marker-clusters-data:/app/cache \
  -v marker-clusters-backups:/app/backups \
  --add-host host.docker.internal:host-gateway \
  -e STASH_URL=http://host.docker.internal:9999 \
  -e STASH_API_KEY= \
  -e STASH_PUBLIC_URL=http://192.168.1.10:9999 \
  marker-clusters

docker logs -f marker-clusters
```

The first start imports your markers (it downloads the image model, about 600 MB), then the server starts: open
`http://127.0.0.1:8766`. Later starts go straight to the server.

| Setting | What to put there |
|---|---|
| `STASH_URL` | Stash as **the container** sees it. `localhost` would be the container itself. Stash on the same computer: `http://host.docker.internal:9999`. Stash in Docker too: put both on one network and use its container name, `http://stash:9999` |
| `STASH_API_KEY` | Only if Stash has a username and password |
| `STASH_PUBLIC_URL` | Stash as **your browser** sees it, for the links that open Stash |

## Watch out for

- **Keep the volume.** Ratings, battles, clusters and every other choice you made are in `/app/cache`. Without `-v ...:/app/cache`
  they are gone with the container. With a folder instead of a named volume, it must be writable for user 1000.
- **Who can reach it.** Behind Docker's port, every visitor can look like the local network to Marker Clusters, so it cannot keep
  strangers out by address. The example opens the port on this computer only (`127.0.0.1:`). To use it from a phone, write
  `-p 8766:8766`, set a password in Settings, and never forward the port to the internet; use Tailscale for that.
- **Updates**: Settings → Updates does not install in a container. Get the new `-linux-update.zip`, copy its files over the folder,
  build again, and replace the container (`docker rm -f marker-clusters`, then the same `docker run`). The volumes stay.
- **The setup page** (`/setup`) only opens on the computer itself, so it is not used here: the settings above take its place.
- **The Stash plugin's Start task** cannot start a container. `--restart unless-stopped` does that; it also makes Restart server work.
- **NVIDIA**: change the PyTorch line in the `Dockerfile` as its comment says and add `--gpus all` (needs the NVIDIA Container
  Toolkit). Vectorizing is several to tens of times faster with it.
