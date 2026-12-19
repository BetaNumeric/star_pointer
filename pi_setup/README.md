# Star Pointer phone controller

The Pi runs satellite tracking without the desktop. On your home Wi-Fi
or phone hotspot, open `http://pizero.local:8000/`. If the name does not resolve,
use the Pi's Wi-Fi address on that network. When the Pi hosts the `StarPointer`
network, join it on your phone and open `http://10.42.0.1:8000/`.

The phone draws the map and computes the displayed satellite positions and
20-minute selected pass in a browser worker. Tap a dot or use the satellite
list to see its direction and straight-line distance. Dashed pass sections
fall outside the mount's reach. The nearest and highest cards compare all
satellites above the horizon. The mount marker shows the Uno's commanded pose.
**Planned mount path** draws the remaining slew in blue and rings its destination.
It estimates the commanded path from the latest Uno report.

**Satellite catalog** defaults to All active satellites and also offers Bright satellites, Space
stations, Weather, Navigation, or All loaded catalogs. Any imported set
already saved in the Pi's orbit cache also appears. The mount follows from the
same set shown on the phone. Change sets while the mount is idle.
Loading a set for the first time requires internet unless it is already saved.
Manual and automatic refresh can download while following, using the
two-hour interval per set. New elements are applied when the mount is idle
or safely waiting between targets. The tracked target shows the age of its
element epoch. Older cached orbits remain available offline.

**Recent launches** covers CelesTrak's last 30 days of launches.
**Public analyst objects** covers publicly released analyst orbits, including
objects with provisional or unknown identities. The **Tracked debris** groups
cover the Fengyun 1C, Iridium 33, and Cosmos 2251 families. Selecting a source
for the first time downloads its current elements. The catalog displays when
that copy was saved. **All loaded catalogs** includes the objects from these
sources once they have been loaded, keeping the newest saved elements for
each NORAD number. The map and tracking calculate current positions from the
saved elements. [CelesTrak public GP groups](https://celestrak.org/NORAD/elements/)

Open **Satellite filters** to narrow both the sky map and the tracking
candidates. Mission and status filters can be combined. Stop tracking before
changing them. Use **All loaded catalogs** to search across the saved orbit
sets, or **Retired and revived examples** for a small bundled set outside the
usual active catalog. Filters require a usable orbit already in the selected
catalog.

- Mission data comes from [GCAT by Jonathan McDowell](https://planet4589.org/space/gcat/)
  (CC BY 4.0). Earth observation includes imaging and Earth science.
  Surveillance includes listed signals intelligence, early warning, and
  defence imaging. Unknown or unlisted means missing or uncertain purpose
  data in the available metadata.
  **Earth observation, surveillance or unknown** matches any of those
  three mission categories.
- **Regular operations ended** uses GCAT's end-of-operations records. The
  narrower **Documented decommissioning** set includes
  [NOAA-15, NOAA-18 and NOAA-19](https://www.nesdis.noaa.gov/news/legacy-orbit-noaa-decommissions-the-poes-satellite-constellation).
- **Zombie / revived** includes GCAT's zombie flag and
  [AO-7's documented return to service](https://www.amsat.org/november-14-is-ao-7s-40th-anniversary-w7o-special-events-station/).
  These records describe past activity. They give no current signal reading.

The metadata date appears next to the filters. To rebuild the bundled lookup,
download [psatcat.tsv and psatcat100k.tsv](https://planet4589.org/space/gcat/tsv/cat/)
and pass their paths to `python tools/build_satellite_characteristics.py`.
Large sets are ready to browse before the Pi initializes all of their tracking
models. The first automatic follow in such a set may take a little longer.
After that, the Pi periodically checks the full set and refreshes the nearby
candidates more often. If a ranking update is delayed, the Pi keeps checking the
tracked satellite's live direction until it can compare candidates again.

**Map layers & legend** has separate star, satellite, and aircraft labels,
distance, selected passes, trails, and aircraft vectors. Aircraft data comes
from [ADSB.lol](https://www.adsb.lol/docs/open-data/api) (ODbL 1.0). The Pi
requests reports while a phone is viewing the layer or the beam interlock
needs the feed. Dashed aircraft vectors estimate reported motion for the
configured number of seconds. They do not represent filed flight paths.
Expired reports disappear from the map.

Choose **Nearest by distance**, **Closest to zenith**, or **Selected satellite**
before pressing **Start following**. The Pi runs the tracking loop and keeps
following if the phone locks or closes the page. Follow at startup uses nearest
distance on the first service start of a Pi boot. A service restart waits for
Start. Enable **Start following on Pi boot** in Settings if you want tracking
at boot. **Resume tracking after Uno reconnects** is off by default. It retries
an interrupted satellite-following session after a valid Uno connection and
current orbit data return. The laser stays off until you turn it on again.
Stop cancels automatic recovery.

The map shows geometric positions above the horizon, regardless of
daylight or whether a satellite is illuminated. Without a synchronized Pi clock,
the phone can preview the map using its own time.

**Aim by direction** takes an azimuth and elevation, checks mount reach, and
moves with laser output off. **Center** and **Aim by direction** use the usual
servo ramp at up to 20°/s, or less if the configured tracking speed is lower.
They reuse the last commanded pose when the Uno has already moved in the
current connection. **Wait across gaps** sets how long tracking waits
for a satellite to reappear in reach (0 disables waiting). Enter observer
coordinates in Settings, or choose **Use phone location** if the controller is
served over HTTPS. Save the settings to apply the new location to the Pi.

**Blank near reported aircraft** is off by default. When enabled, the Pi checks
the configured exclusion radius even if the phone sleeps. It blanks the beam
when the mount crosses an exclusion zone or aircraft reports are unavailable
or stale. ADS-B coverage is incomplete and reports can be delayed.

Open **Manual control**, choose **Enable manual control**, and drag the stick
to pan and tilt. Arrow keys work while the stick has focus. Releasing it or
losing the connection stops the jog. The laser stays off during manual moves.
With the mount holding still and a safe indoor beam stop in place, **Test
laser** emits a two-second pulse. The intensity slider sets the Uno's PWM duty
cycle on PWM firmware. It applies on release and saves the setting.

Browser satellite calculations use the bundled
[satellite.js 6.0.2](https://github.com/shashwatak/satellite-js) library, under the
[MIT license](../phone_controller/vendor/SATELLITE-LICENSE.md). The map shares
the [desktop star catalog](../data/README.md).

On the Pi, get the controller key with:

```sh
cd ~/star_pointer
.venv/bin/python pi_controller.py --show-key
```

Enter it on the phone. **Remember on this phone** saves the key across app
restarts. Clear the checkbox to keep it for the current browser session.
Use the same address each time, since each hostname or IP address has separate
browser storage. `http://pizero.local:8000/` can keep the same address on home
Wi-Fi and the Pi hotspot when your phone supports local hostname discovery.

Open **Settings → Phone compass** to measure the mount heading. With the
mount centered, hold the phone flat with its top edge facing the direction
of positive tilt at pan 0°. Keep the phone clear of motors and steel.
Tap **Enable compass** and allow Motion & Orientation access if prompted.
For true north, enter your local magnetic declination, with east positive.
**Use heading** fills the field. Review it and tap **Save settings** to apply.
On the Pi's HTTP address, **Open phone compass** opens an HTTPS page that
needs internet access. You can return with the reading or copy it into the
controller if your installed app opens a separate browser.

**Settings → Use phone location** fills the latitude and longitude for
review. Over HTTP, the controller opens the HTTPS location page for browser
permission and sends the coordinates back in the URL fragment. Tap **Save
settings** to apply them. The controller confirms a successful save or
phone clock update.

Open **Meteosat rapid scan** below the sky map to see the latest EUMETView
infrared scan of Europe. The browser fetches the image over the internet
and checks for a new frame each minute while the panel is open and visible.
The timestamp is the published scan time in UTC. The five-minute scan
cadence and the time it takes a frame to appear are separate.
**Show Meteosat-11 on sky map** selects it in the current catalog when visible.
For original SEVIRI data, use the [EUMETSAT Data Store](https://data.eumetsat.int/).

**Re-entries** shows CelesTrak's reported decays from the last 60 days.
Orange rings flag objects in the selected catalog with an apogee of at most
250 km and orbital elements within 48 hours. This is an orbital altitude
filter. Published prediction windows get violet rings. Under **Map layers &
legend**, **Re-entry highlights** controls both colors.
Under **Satellite catalog → Satellite filters**, **Re-entry view on sky map**
offers all satellites, both candidate groups, published predictions only,
very low orbits only, or ghost orbits only. This controls the satellite
markers, pass line and picker on the map.
**Reported decays** in the same section has a filter for satellites, rocket
bodies, debris and other objects. Select a report to draw its **Ghost orbit** as a dashed blue-gray
line. The browser models the latest pass above your horizon during the
24 hours before the available element epoch.
The map shows the date of the elements and the modeled pass. These paths
are display overlays. The Pi can use an orbit from its saved catalogs or
download an archive entry on demand and keep it for repeat viewing.

To enable forecasts, add a private `.space-track.json` in the Pi controller's
data directory (`~/star_pointer` by default), with `identity` and `password`
string fields for your Space-Track account. Set its permissions to `600`
and restart the controller. The Pi checks USSPACECOM's Tracking and Impact
Prediction reports through [Space-Track](https://www.space-track.org/documentation)
at most once an hour. CelesTrak checks run at most once per day. The panel
displays the source dates and keeps the last successful data on the Pi.

Let the Pi
start its service and use the panel to start following, center, stop, or change
settings. **Forget this phone** clears the saved key. **Stop** ends
tracking and disables the Uno's outputs. The laser starts off. Enable **Follow
automatically at startup** in Settings after checking the mount heading,
coordinates and startup angles. A stopped service or lost Uno connection
requires a fresh start, apart from the configured boot behavior.

## Home Wi-Fi or phone hotspot

The default is to join an available saved Wi-Fi network. Both the home network
and `iPhoneTim` are saved on this Pi with automatic connection enabled. The Pi
hotspot fallback is optional and disabled by default. To turn off an existing
fallback setup, run this once on the Pi:

```sh
sudo sh ~/star_pointer/pi_setup/use-saved-wifi.sh
```

This stops and disables the hotspot timer and prevents the `StarPointer`
profile from connecting automatically. If that hotspot is active, it also
disconnects it so NetworkManager can reconnect to saved Wi-Fi. An SSH session
over the Pi hotspot will disconnect during the switch.

To save a phone hotspot, enable **Maximize Compatibility** on the iPhone (or
2.4 GHz on other phones), then join it from the Pi's Wi-Fi menu or run
`sudo nmcli --ask device wifi connect 'Your hotspot name'` directly on the Pi.
NetworkManager remembers the connection. The phone must allow access to its
hotspot clients for this method to work.

## Optional Pi hotspot fallback

To enable the fallback explicitly, run this in the Pi's terminal:

```sh
cd ~/star_pointer
sudo sh pi_setup/install-hotspot.sh --enable-fallback
sudo nmcli --show-secrets -g 802-11-wireless-security.psk connection show StarPointer
```

The installer adds a WPA-protected `StarPointer` network. With `--enable-fallback`, a timer checks for a
disconnected Wi-Fi interface starting about 45 seconds after boot. An active
home or phone-hotspot connection takes precedence. Once the fallback is up, it
stays available until you choose another network or restart. Join `StarPointer`
using the Wi-Fi password printed by the second command and choose to stay
connected if the phone reports that the network has no internet.

The profile uses WPA2/CCMP with protected management frames disabled for the
original Zero W's Broadcom driver on Trixie. If an older profile reports
`supplicant-timeout` or `key setting validation failed`, rerun the installer to
apply these compatibility settings while retaining its Wi-Fi password.
Running the installer without `--enable-fallback` disables fallback again.

While the Pi is connected to home Wi-Fi or your phone's hotspot, the fallback
network is inactive and `10.42.0.1` is unavailable. To select the Pi hotspot
manually, run `sudo nmcli connection up StarPointer` on the Pi. This switches
its Wi-Fi connection. To return to a saved Wi-Fi network, select that network
in the Pi desktop or run `sudo nmcli connection up 'Your saved network name'`.

The controller uses saved orbits offline. After a cold start
without online clock synchronization, use **Use phone time** to supply the UTC
time for the current service session. This updates Star Pointer's clock. Saved
orbits continue to work as they age, and the panel shows when the data is over
seven days old. Internet access lets the Pi refresh orbits and synchronize time.

The HTTP controller is for a trusted local network. For PWA installation on a
phone, serve it through HTTPS with a certificate the phone trusts. The browser
page works on the hotspot without installation.

## Install the boot service on another Pi

The service assumes the project and its Python environment are in
`~/star_pointer`, the account has `dialout` access, and the Uno uses
`/dev/ttyUSB0`. Adjust `--serial` in the user service for a different port.
Only one app can have the Uno open at a time.

```sh
cd ~/star_pointer
mkdir -p ~/.config/systemd/user
install -m 644 pi_setup/star-pointer.service ~/.config/systemd/user/
sudo loginctl enable-linger "$(id -un)"
systemctl --user daemon-reload
systemctl --user enable --now star-pointer.service
```

Run `tail -n 60 ~/star_pointer/controller.log` to see recent events, or
`tail -F ~/star_pointer/controller.log` to watch live. The service records
tracking starts, stop reasons, Uno connection events, and slow control loops.
Durations are in seconds and timestamps are in UTC. The current file and three
backups use about 1 MiB in total. For the system journal, use
`journalctl _SYSTEMD_USER_UNIT=star-pointer.service`.

If a Uno status report is invalid or goes stale, the controller sends Stop
and re-establishes the firmware handshake on the existing port.

Under **System**, **Restart Star Pointer** restarts the user service without
rebooting. **Reboot Pi** and **Shut down Pi** ask the operating system to
perform a normal reboot or shutdown. The controller stops tracking and waits
for the Uno's outputs to switch off before requesting the action.

On a headless Pi, an administrator can enable the two OS power actions once
from an SSH terminal:

```sh
cd ~/star_pointer
sudo sh pi_setup/enable-power-controls.sh "$(id -un)"
```

The rule grants the service account only the reboot and power-off permissions.
It preserves system shutdown inhibitors. Run
`sudo rm /etc/polkit-1/rules.d/49-star-pointer-power.rules` to revoke the grant.
After a shutdown, the phone controller becomes unavailable until the Pi is
powered on again.

Run `python pi_setup/deploy.py timpi@pizero.local` from the workstation to
update an installed controller. The deployer requires an idle mount, backs
up replaced files, verifies the version after starting idle, and restores
the previous files if activation fails. Use `--identity` for a dedicated
SSH key or repeat `--file` for a scoped update. Keep the backup until the
update is confirmed.

To use the desktop
app with the Uno, run `systemctl --user stop star-pointer.service` first. Use
`systemctl --user start star-pointer.service` to return to the phone controller.
