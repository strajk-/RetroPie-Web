# RetroPie-Web for Android

<p align="center">
  <img src="https://raw.githubusercontent.com/strajk-/RetroPie-Web/main/docs/screenshots/app-start.png" alt="The app's start page on a TV: four arcades found on the network as cards, two of them paired, one new, one offline, with the remote's ring on the first" width="100%">
  <br><sub>The start page on a TV: the arcades it found on the network, with the remote's ring on the first.</sub>
</p>

The panel in an app, for Android TV, phones and tablets. One APK runs on all of them. It needs RetroPie-Web 1.4.0
or newer on the arcade.

- Finds the arcades on your network by itself; others can be added by their address.
- Pairs with an arcade once, when an administrator confirms a 4-digit code.
- Fills the screen with the panel, where the TV remote moves a ring.
- Leaves keyboards and game controllers to the arcade, as a browser does.
- Plays the stream with its own player (Native Player), with less delay than the browser view.
- Updates itself from the project's releases, and can go back to an earlier version.

For installing and using the app, see [On your TV](../README.md#on-your-tv) in the main README. Below: how it works,
how to build it, and how to test it.

## Contents

- [How the pieces fit](#how-the-pieces-fit)
- [The remote on the panel](#the-remote-on-the-panel)
- [Pairing](#pairing)
- [Updates and versions](#updates-and-versions)
  - [How an update arrives](#how-an-update-arrives)
  - [Version numbers](#version-numbers)
  - [Installing a version](#installing-a-version)
  - [Trying updates without a release](#trying-updates-without-a-release)
- [Building](#building)
- [Testing without a TV](#testing-without-a-tv)

## How the pieces fit

The app's only page of its own is the start page, where you pick or add an arcade. Everything after that is the
panel, as a browser shows it. The files are under `app/src/main/`; the Java ones in
`java/io/github/strajk/retropieweb/`.

| File | What it does |
|---|---|
| `assets/start/` | The start page (HTML, CSS, JS). The same files run in a browser for designing it: `python -m http.server 8098 -d android\app\src\main\assets\start`, then http://127.0.0.1:8098. In a browser, `preview.js` fills it with made-up arcades and adds a button for every state; the APK leaves it out. |
| `MainActivity.java` | The window (a WebView), the start page's link to the app (`window.ArcadeApp`, see the top of `start.js`), pairing, downloading updates, and the remote's Back and Menu buttons. |
| `Arcades.java` | The arcades this device knows, and the check whether an address is a panel (`/auth/hello`). |
| `Discovery.java` | Finds arcades on the network. Each arcade announces `_retropie-web._tcp` through Avahi (`pi/etc/avahi/services/retropie-web.service`). |
| `Keys.java` | The keys this device got from pairing, one per arcade, encrypted with a key in Android's keystore. |
| `Updater.java` | Updates of the app itself, from the project's releases. |
| `ApkProvider.java` | Lends a downloaded update to Android's install screens. |
| `Ask.java` | The app's own two-answer question (leaving an arcade), in the start page's look. |
| `NativeVideo.java` | The Native Player: the panel's Low latency stream (WebRTC) played by the app, under the page, which turns its picture area see-through (`www/stream.js`, `NativePlayer`). The page reaches it as `window.ArcadeVideo`. |
| `DirectDecoder.java` | The Native Player's decoder: Android's own, writing straight onto the video surface (about 20 ms less than WebRTC's own on a TV box). When it can't start or shows no picture, WebRTC's own takes over by itself. |

On the start page, an arcade's options open with Menu, a controller's ≡, or OK (A) held down. OK acts when it is
let go, so a hold is not also a press.

## The remote on the panel

`MainActivity` hands the remote's arrows and OK to the panel's `www/tv.js`, which every panel page loads.

- The arrows move a ring to the nearest item in that direction. The ring follows menus, dialogs and layers as they
  open and close. On a slider, Up and Down change it.
- OK reaches the page as a real press, because full screen only follows one.
- Back goes one step at a time:
  1. close an open menu or dialog (`tv.js`)
  2. bring back a hidden top bar
  3. leave full screen
  4. go back through the panel's pages
  5. ask before the step back to the list of arcades (`Ask.java`)

  In full screen the app catches Back before the web view, which would otherwise just leave full screen. Some
  remotes count as keyboards and send Escape for Back: the app takes that Escape itself and goes the same steps.

Only the remote moves the ring. A key counts as the remote's when its device has no letter keys and no
game-controller buttons, or calls itself a remote. Keyboards and game controllers reach the page untouched, as the
arcade's controllers. On panel pages the app drops the keys Android makes up from controller buttons (A as OK, B as
Back), so a controller never clicks or leaves.

## Pairing

The app signs in to an arcade with a key instead of a password. It gets the key once, by pairing:

1. When you choose an arcade it has no key for, the app asks for a code: `POST /auth/pair` with its name and model.
   The arcade answers with a 4-digit code (valid for 5 minutes) and a request id that only the app knows.
2. The start page shows the code. An administrator enters it on the arcade's Devices page
   (`www/devices.html`), or turns the device down there.
3. Meanwhile the app asks `GET /auth/pair/<request>` every 1.5 s. Once the code is entered, the answer carries the
   device's key, that one time only. The arcade keeps just its hash (`devices.py`).
4. To open the panel, the app loads `/auth/device` with the key in the `Authorization` header (never in an
   address). The arcade answers with a session cookie and the panel.

Afterwards:

- The app learns that it was unpaired from its regular check (`/auth/hello` with the key), or from a sign-in that
  ends on `/login?device=unpaired`. The arcade's card then shows "New" again, and choosing it pairs anew.
- "Forget" and "Pair again" unpair the old key on the arcade (`DELETE /auth/device`).
- An arcade whose panel is older than pairing (`/auth/hello` without `"pairing": true`) opens on the panel's own
  sign-in page.

## Updates and versions

### How an update arrives

- The app has its own version (`appVersion` in `app/build.gradle.kts`), apart from the panel's. It goes up only when
  the app changes.
- Every panel release carries the current APK as `RetroPie-Web-App-<version>.apk`, next to the ZIP. The panel's
  updater only takes the ZIP.
- When the app starts, and when it comes back after an hour, it reads the latest release in the background
  (`Updater.java`). If that has a newer version, the version at the top right of the start page turns into
  "Update to x.y.z".
- That button opens the version dialog: every app version the releases carry, newest first, each with its date and
  its changes. The changes are the release notes' section under a heading starting with "App" (`## App 1.0.1`),
  from the release the version first came with.

### Version numbers

Any listed version can be installed, newer or older. Android installs an APK over the same or a lower build number
(`versionCode`), and the build number is the version's first number:

| Versions | Build number | Can be installed over each other |
|---|---|---|
| 1.0.0 to 1.x.y | 1 | Yes, in both directions, keeping the app's data |
| 2.0.0 to 2.x.y | 2 | Yes among themselves and from 1.x; not back to 1.x ("can't go back" in the dialog) |

A change older versions can't follow, such as saved data they can't read, gets a new first number. Within one first
number, keep the app's saved data readable for older versions.

### Installing a version

1. The first time, Android asks to let the app install apps (Install unknown apps).
2. The app downloads the APK, with progress, speed and time left, and checks it against the SHA-256 that GitHub
   publishes for it.
3. It opens the APK in Android's own install screens (`ApkProvider.java` lends them the file). Android asks to
   confirm, takes only an APK signed with the same key, and closes the app to install it.
4. Android ends on "App installed" with Open under the ring, which starts the new version.

The app can't reopen itself: Android 10 and newer don't let an app come to the front from the background, even
after an update. If someone cancels in Android's screens, the dialog says the version wasn't installed and offers
Try again.

### Trying updates without a release

1. Build a few versions with `-PappVersion=x.y.z`, all with `-PreleasesUrl=<an address that answers like GitHub's
   /releases and /releases/latest>`.
2. Serve those answers and the APKs from the PC; the emulator reaches it at 10.0.2.2.
3. `preview.js` shows every state of the version dialog in a browser.

## Building

You need a JDK (17 or newer) and the Android SDK (`ANDROID_HOME`). Gradle comes with the wrapper.

```powershell
cd android
.\gradlew.bat assembleDebug
```

- The debug build is `app\build\outputs\apk\debug\app-debug.apk`; `adb install -r` it. It is signed with this
  PC's own debug key, so it can't be installed over a released app, or the other way round, without uninstalling
  first.
- `assembleRelease` makes the release build, `app\build\outputs\apk\release\app-release.apk`. Android installs an
  update only over an app signed with the same key, so releases are signed with the project's own key, kept in
  `secrets\` at the repository's root and never in git. Without that folder a release build comes out unsigned.

## Testing without a TV

For an Android TV emulator, get the system image with `sdkmanager "system-images;android-36;android-tv;x86_64"`
and make an AVD from the `tv_1080p` device (1920x1080 at density 320, so pages see 960x540, as on a 1080p TV).

The emulator has no game controllers, no TV remote, and doesn't hear the arcades on your network. The tools in
`tools/` make up for that (Windows, Python 3, no extra packages):

| Tool | What it does |
|---|---|
| `python tools\xbox_to_android.py` | Plays a controller on the PC (any XInput one: Xbox 360, Xbox One) into the emulator as an Xbox Wireless Controller, through Android's own `hid` tool. `--test` checks the chain without a controller. |
| `python tools\pads_to_android.py --count 3` | Plugs in several virtual controllers, pressed with commands on its input (`1 a`, `2 lx 1`, `drop 2`, `add`): for testing the panel's controller cards. Each has a product id of its own, because Android merges look-alike devices without a serial number into one. |
| `python tools\remote_to_android.py` | Plays a TV remote into the emulator, as a real remote device, from a small window on the PC (arrows, OK, Back, Home, Menu, volume; the PC's arrow keys and Enter work while it has the focus). `--press up up ok back` presses without a window, for scripts. The emulator's own D-pad comes through its keyboard, which the app treats as a keyboard (an arcade controller). |
| `python tools\mdns_to_android.py --local <this PC's address>` | Lets the emulator find arcades: it never hears multicast DNS, so this asks the network every few seconds and replays the answers inside the emulator, where Android's discovery service takes them as real. |
| `python tools\mdns_query.py` | Asks the network and prints what answers, for checking an arcade's announcement. |

A debug build lets Chrome's developer tools into its pages: `adb forward tcp:9333
localabstract:webview_devtools_remote_<pid>`, then http://127.0.0.1:9333/json.
