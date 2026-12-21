# TV Photos & Audio App

**A virtual photo frame with background music.** It runs on your NAS or home server and plays in
any device with a web browser – a smart TV, a PC, a laptop or a tablet. Pick what to watch (random
photos, *this day in the past*, a chosen year) and what to listen to (internet radio, nothing, or
Spotify sent from your phone), press Play, and your own photos fill the screen.

Your photos never leave your home: they are read straight from your disk, read-only.

![Main screen](docs/menu.png)

**During the slideshow:** the photo with its date and folder at the bottom left, and a blurred copy of the
photo filling the rest of the screen (the photo in the screenshots is invented, drawn for this page).

![Slideshow](docs/slideshow.png)

**After pressing OK:** what is playing, the photo date and path, and a button bar for the TV remote.

![Slideshow with the info panel and buttons](docs/slideshow-controls.png)

## Features

- **Slideshow from your own photo folders:** random order without repeats, smooth cross-fade, the
  next photo is prepared in advance. JPG/JPEG only (RAW files such as CR2 are skipped).
- **Quick start**, or a launch picker: **Random** / **This day in the past** / **Year ◀ 2019 ▶** ×
  **radio** / **No music**.
- **Photo dates** from folder names (`2019_08_15`, `2019_08_15-16`, `2019_08_15-09_01`, `2019/08/15`,
  `15. srpna 2019`, `2019 August`, a trip over New Year `2026_12_28-01_01`…, the day/month order is learned
  from your folders) or from the
  EXIF date stored in the photos. Subfolders inherit the date of their parent.
- **Caption** with the photo date and/or folder name; **blurred background** behind photos that do not
  fill the screen (portrait photos look great).
- **Photo quality:** Full HD, 4K or original. Big photos are shrunk on the server; only the last 200 are
  cached (about 100 MB in Full HD, 300 MB in 4K – the same for 10,000 or 80,000 photos).
- **New photos are found automatically** (every 15 minutes to once a week), or right away with
  *Search for new photos now*; the settings show when the last and next search happen.
- **Internet radio:** preset stations, search in the [radio-browser.info](https://www.radio-browser.info)
  database, or add any stream address. The order of the list is the order in the menu.
- **Spotify Connect receiver (optional):** the server appears in the Spotify app as a speaker; the
  music plays through the browser together with the photos. When nobody has listened for 5 minutes
  (adjustable), the speaker disconnects, so forgotten music does not start unexpectedly the next time.
- **Remote-control friendly:** works with the arrow keys and OK of a TV remote. On TVs whose browser
  uses a pointer, OK opens an info panel with a wide button bar.
- **Pauses** when the TV switches to another app, and continues when you come back.
- **Czech and English** user interface.
- **No account needed** in the app; optionally log in with your QNAP NAS account to see more folders.
- **No build step:** the official `python:3.12-slim` image plus the app folder. Python standard library
  only; Pillow (photo shrinking) and the Spotify tools are installed automatically at start.

![Settings](docs/settings.png)

## How it works

```
 photos (read-only) ──► server.py (port 8090) ──► web page in the TV / PC browser
                         ├─ dates.py   photo dates (folder names / EXIF)
                         └─ spotify.py Spotify receiver ──► MP3 stream (port 8092) ──► same page
```

Everything runs in **one container**. Settings live in `data/settings.json`; shrunk photos in
`data/cache` (the last 200 photos: about 100 MB in Full HD, 300 MB in 4K – independent of the library size).

## Installation

You need a computer that is always on in your home network and runs Docker – typically a NAS. The
app was written for and tested on a **QNAP NAS with an Intel CPU** (Container Station) with a **Samsung smart TV**
(2021, Tizen) and a PC browser.

### QNAP (Container Station)

1. Create the shared-folder path `Container/tv-photo-audio-app/` with two folders: `app` and `data`.
   Create them **before** the first start, otherwise Docker creates them owned by root.
2. Copy the contents of this repository's `app` folder into `Container/tv-photo-audio-app/app`.
3. Container Station → *Applications* → *Create* → paste [`deploy/docker-compose.qnap.yml`](deploy/docker-compose.qnap.yml).
   Adjust `PUBLIC_SHARES` and `PHOTO_DIR` to your photo folder.
4. Open `http://<NAS-IP>:8090` in the TV browser and add it to the browser's favourites.

The first start takes a few minutes (Pillow, ffmpeg and the Spotify receiver are downloaded).

### Any other Docker host

Use [`deploy/docker-compose.yml`](deploy/docker-compose.yml): mount your photo folder under `/shares/<name>`
and set `PUBLIC_SHARES=<name>` and `PHOTO_DIR=<name>`. The QNAP NAS login simply does not apply.

**Updating:** replace the files in `app` and restart the container (changes in `app/static` need only a
page reload). After changing the compose file, recreate the container.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8090` | Web page |
| `PHOTO_ROOT` | `/shares` | Folder in the container that holds the shared folders |
| `PUBLIC_SHARES` | `Multimedia` | Top-level folders everyone may see without logging in (comma separated) |
| `PHOTO_DIR` | `Multimedia/photo` | Starting photo folder (can be changed in the app, per user) |
| `DEFAULT_LANG` | `cs` | `cs` or `en` (can be changed in the app) |
| `DATA_DIR` | `/data` | Settings, cache, Spotify login |
| `NAS_URL` | *(auto)* | QNAP web address for the optional NAS login |
| `SPOTIFY` | `1` | `0` turns the Spotify receiver off |
| `SPOTIFY_PORT` | `8092` | Spotify stream |

Everything else is set in the app: `http://<server>:8090/settings.html`.

## Using it on a TV

- Open the page in the TV's web browser and save it to the favourites / home page.
- **OK** shows what is playing, the photo date and folder, and a button bar (previous / next photo,
  other radio, menu). **Back** returns to the menu.
- On some TVs the arrow keys move a pointer instead of reaching the page; it is hidden in fullscreen and
  appears after OK – move it to the buttons and press OK.

## Spotify (optional)

The receiver uses [librespot](https://github.com/librespot-org/librespot) (taken from the
[raspotify](https://github.com/dtcooper/raspotify) package, **x86-64 only**) and announces itself on the
network through Avahi. It needs **Spotify Premium** and the container in the host network
(`network_mode: host`) so phones can find it. librespot is **unofficial** software, not endorsed by
Spotify – use it at your own risk, or turn it off with `SPOTIFY=0`.

Spotify refuses to play some accounts through librespot even within a Premium Family plan (seen with a
child's account: every track fails with `audio key error`). Such a family member can still choose the
music: start playback on the speaker from an account that works and open a **Jam** – the others join it
and add or skip songs from their phones.

## Security

- The app is meant for your **home network only**. It has no password of its own: anyone on the network
  can open it and see the public folders. **Do not expose it to the internet.**
- Photos are mounted **read-only**; the app never changes them.
- The optional NAS login sends the password only to the NAS and does not store it; it keeps a session
  cookie for 365 days. Permissions are checked per top-level shared folder.
- For talking to the NAS itself the app accepts its self-signed certificate.

## Limitations

- Optional NAS login works with **QNAP** only (accounts with two-step verification are not supported).
- The Spotify receiver needs an **x86-64** server.
- Tested mainly on one NAS and one TV model. Older TV browsers support only ES2017 JavaScript, so the code
  avoids newer syntax.

## Credits

Idea, requirements and testing on real hardware by the author. The code and documentation were
written with the help of [Claude](https://claude.ai), an AI assistant by Anthropic, and reviewed
and tested by the author.

## License

[MIT](LICENSE). Radio stations, Spotify and librespot belong to their respective owners.

---

## Česky

**Virtuální fotorámeček s hudbou na pozadí.** Běží na NASu nebo domácím serveru a přehrává se v jakémkoli
zařízení s webovým prohlížečem – na chytré TV, počítači, notebooku nebo tabletu. Vybereš, co chceš
sledovat (náhodné fotky, tento den v minulosti, určitý rok) a co poslouchat (internetové rádio, nic, nebo
Spotify z mobilu), stiskneš Přehrát a obrazovku zaplní tvoje fotky. Fotky nikdy neopustí domov – čtou se
přímo z disku, jen pro čtení. Instalace a nastavení viz anglický návod výše; aplikace je česky i anglicky.

Nápad, požadavky a testování na skutečném zařízení: autor. Kód a dokumentace vznikly s pomocí AI
asistenta [Claude](https://claude.ai) od společnosti Anthropic; autor je zkontroloval a otestoval.
