# Marker Maker

Make scene markers while you watch, without leaving the player.

- Set the **start** and **end** at the player's current time with a shortcut: a keyboard key or a mouse button
  (the side buttons, or the middle button). The panel has the same buttons.
- The range shows on the seek bar. Drag either end to move it; the picture follows so you can see where it is.
- **Long videos**: a zoomed bar in the panel shows just the part around the range, so an end can be set to a fraction
  of a second on a video of hours too.
- Set only a start and the end follows at the **default length** (20 s unless you change it). Set only an end and
  the start goes that far before it.
- Pick the **primary tag** from chips. Tags with the most markers come first; type to find any other tag (names and
  aliases). Tags you mark as ignored are left out.
- The **title** is optional: left empty, the marker takes the primary tag's name.
- **Save** creates the marker and starts Stash's generate task for it (the marker options chosen under
  Settings → Tasks → Generate; the video preview and the screenshot when none are chosen there).

## Install

In Stash: Settings → Plugins → Available Plugins → **Add Source**, with
`https://raw.githubusercontent.com/xen0xen/marker-clusters/main/stash-plugin/index.yml`.
Then install "Marker Maker" from that list and reload the browser page. Check for updates offers new versions later.
Marker Clusters itself is not needed. If you copied the folder in by hand before, delete that copy first (your
settings are kept in Stash's own settings).

Or by hand:

1. Copy the `markerMaker` folder into Stash's plugins folder (Settings → System → Plugins path; often
   `~/.stash/plugins`, or `plugins` next to Stash's config file).
2. Settings → Plugins → **Reload plugins**, then reload the browser page.

On a scene's page a small **Marker** button then appears in the bottom right corner.

## Use

| Action | Default shortcut |
|---|---|
| Set start | `Z` |
| Set end | `X` |
| Save | `Shift+X` |
| Clear the range | `Esc` (with the panel open) |

**The zoomed bar** appears in the panel once a range is set:

- Drag an end, or drag the range between them to move it as a whole. Near the side of the bar the view moves along.
- Drag beside the range to move the view; tap or click to go to that time.
- The white line is the player's time: drag it to move the player, the range stays. Near the line a drag moves the line,
  elsewhere in the range it moves the range.
- `±` next to the bar opens the buttons for zoom and small steps. `−` / `+` show more or less; the button between them (the bar's width in time) goes back to the whole range.
- The buttons below move one end in steps of 1 or 0.1 s; the middle one switches between start and end. With a
  keyboard: `←` / `→` after clicking an end (0.1 s, with `Shift` 1 s).

In the title box, `Enter` saves and `Esc` leaves the box. The play button in the panel plays the range and stops
at its end.

Shortcuts are changed in the panel: gear button → click a shortcut → press a key or a mouse button. `Esc` cancels,
`Backspace` removes the shortcut. A key or button given to one action is taken from any other action that had it.
Mouse side buttons work directly; while a side button is a shortcut, it no longer goes back or forward in the
browser on the scene page. Buttons that your mouse's own software turns into keys work too.

Shortcuts take priority over Stash's own keys of the same name on the scene page (for example a shortcut on `O`
would no longer count an O). They are ignored while you type in a text box.

**Moving the panel:** drag it by its header (or the closed Marker button) to anywhere on the page. The place is
remembered in this browser, kept from the nearest corner so it stays there when the window changes size; full
screen has its own place. Settings → Reset position puts it back in the bottom right corner.

In full screen the panel moves into the player.

## Marker Clusters button

Settings → *Marker Clusters button* puts an **MC ▾** button next to Save. Its menu opens the scene in Marker
Clusters in the same tab: **Scene details** (the Scenes page with this scene open) or **Scene sprite** (all its sprite
frames). The menu also shows the address it goes to; if the page stays empty, check that this address opens in
the same browser. The browser's Back returns to the scene, with a range or title not saved yet still there; from
Marker Clusters 1.48.170 on, its Stash links on those pages come back in the same tab too, and from
1.48.173 on with the scene's queue (the filtered list it was opened from). Off by default.

Marker Clusters' address is taken, in this order, from: this plugin's *Marker Clusters address* (a full address or
just the port), the Marker Clusters plugin's own address setting, what the Marker Clusters plugin reports
(version 1.5 or later), or port 8766. `127.0.0.1` and `localhost` in the address stand for the PC that runs
Stash, so the button also works from another device (the browser's name for Stash is used instead).

## Settings

All are in the panel (gear button) and saved in Stash's plugin configuration, so every browser gets them:
default length, the three shortcuts, whether to generate previews after saving, the Marker Clusters button and
its address, and the ignored tags (Ignored tags → tap chips to hide or show them). All but the ignored tags also
appear under Settings → Plugins.

## Notes

- Works with Stash's own interface (the scene page's video.js player). Not tested with replacement interfaces.
- Times come from the player, so they are right also when Stash transcodes from a later start point.
- Marker end times need Stash 0.28 or later. Before 0.32, Stash makes marker previews of at most 20 s whatever the
  end time; from 0.32 the preview follows the end time (Settings → Max marker preview duration can limit it).
- On a Stash that cannot generate a single marker, the generate task runs for the scene's markers instead
  (existing files are kept).

MIT license, as the rest of this repository. Icons: [Tabler Icons](https://tabler.io/icons) (MIT).
