# Grid Keeper

See and control your EcoFlow and Bluetti home batteries from your own web page, with no vendor cloud and no internet needed.

![The Overview page](images/overview.png)

*All pictures show made-up data.*

**Unofficial, not made or supported by EcoFlow or BLUETTI. It switches real household power. Read [Safety](#safety) first and use it at your own risk.**

## Features
**Overview.** Every battery, every circuit and what the house is using, live on one page. See how much comes from the grid, solar and batteries, and tap a bar to see how it's worked out. Turn circuits on and off with a tap.

**Map.** See where the power flows, from the grid, solar or generator, through the panel, to each battery and what it runs. Tap anything on it for details and settings. A second view shows the radio boards and their signal.

![The map](images/map.png)

**History.** Energy used each day, what it cost and what solar saved, totals for each circuit, battery levels and house use over time, every past power outage, and a log of what was switched.

![History](images/history.png)

**Settings for your devices, without the vendor's app.** Operating mode, charge limits and speed, backup reserve, outage priorities, generator and solar input limits, AC and DC outputs, ECO mode, screen timeout. It asks before it changes anything, then reads the setting back to confirm it. What you can change depends on the unit: see [What works with it](#what-works-with-it).

<img src="images/settings.png" width="49%" alt="Delta Pro Ultra settings"> <img src="images/battery.png" width="49%" alt="Bluetti battery settings">

**Blackout mode.** When the grid goes down, the page shows how long the battery lasts, what uses the most and which batteries are low. Afterwards you can review the whole outage. If a circuit that charges a battery is still off once the power is back, you get a warning. The optional Android app also sounds an alarm.

![Blackout mode](images/blackout.png)

**Automatic mode for solar (Bluetti).** Can switch a battery to solar priority when there's enough sun, and back when there isn't. Off unless you turn it on. If the Pi stops, the boards put those batteries back on the grid after 10 minutes.

**Sun forecast (optional).** Enter your location and solar panels in Settings to see how much sun, and about how much solar power, to expect today and tomorrow, and how today's harvest compares. It's only shown and doesn't control anything.

**Your names.** Rename batteries and circuits from the page. Circuit names are saved in the Smart Home Panel.

**Private.** Runs in your home, behind a password, with encrypted radio messages. It works on a phone too:

<img src="images/phone.png" width="260" alt="On a phone">

## Try it first, without any hardware
On any computer with Python 3:
```
git clone https://github.com/SurvivorGrim/GridKeeper
cd GridKeeper
python3 demo.py
```
Then open http://127.0.0.1:8000. Press anything you like: nothing real is connected.

## How it works
```
 battery  <--Bluetooth-->  small radio board  <--long-range radio-->  receiver + Raspberry Pi  <--home network-->  your phone, tablet or PC
```
- A **small radio board** (about the size of a matchbox) sits next to each battery and talks to it over Bluetooth, like the vendor's app does.
- The boards pass everything on by **LoRa**, a long-range radio. It doesn't use Wi-Fi, so it also reaches a shed or barn. The messages are encrypted.
- A **Raspberry Pi**, a small computer that's always on, collects the readings and shows the web page.

## What works with it
| Unit | You see | You can change |
|---|---|---|
| EcoFlow Smart Home Panel 2 | grid, house use, all 12 circuits | circuits on and off, outage priorities, operating mode, backup reserve, charging power and limit |
| EcoFlow Delta Pro Ultra (through the panel) | battery, input, output | input limit for a generator or solar |
| Bluetti Elite 100 V2, Elite 200 V2, Apex 300 | battery, power in and out | AC and DC output (the Apex 300 has DC only with its Hub D1), working mode, charge range and speed, grid amps, ECO, screen timeout |
| Bluetti Elite 10 | battery, power in and out | AC and DC output, ECO, screen timeout |

You don't need all of them. One battery is enough. Without a panel, the panel's boxes on the page show "?". Other models won't work without changes to the code.

## What to buy
| Part | How many |
|---|---|
| Raspberry Pi 5 with power supply and SD card (32 GB or more) | 1 |
| **LilyGO T-Beam v1.1** or **LoRa32 V2.1**, 915 MHz | 1 as the receiver, plus 1 if you have the Smart Home Panel 2 |
| **Heltec WiFi LoRa 32 V3**, 915 MHz | 1 for each Bluetti |
| USB **data** cables that fit the boards | 1 per board |

Each board needs its antenna, usually in the box. The ready-made board software is for 915 MHz, **the US band only**. Elsewhere, see [Other countries](#other-countries).

## Set it up
**1. Prepare the Pi.** With [Raspberry Pi Imager](https://www.raspberrypi.com/software/), put the current Raspberry Pi OS (Debian 13 "trixie" or newer) on the SD card. In its settings, choose a username and password. Start the Pi and open its Terminal.

**2. Install.** Type these lines, one at a time:
```
git clone https://github.com/SurvivorGrim/GridKeeper
cd GridKeeper
./install.sh
```

**3. Answer the questions.** The guided setup starts by itself. It:
- asks for a password for your page
- puts the software on each radio board when you plug it in
- finds your batteries over Bluetooth and pairs each with its board
- asks what powers what, so you can't switch off Grid Keeper's own power by mistake

Keep the Pi within Bluetooth range of a battery while you add it, or type its address yourself. **Always screw on a board's antenna before giving it power.**

**4. Open your page.** At the end you get its address, like `https://192.168.1.50:8443`. The browser warns about the certificate because the Pi made its own. That's expected on your own network.

To open the setup again, for another battery or a replacement board: `~/pw/bin/python ~/lora/setup.py`

**To update later:** `cd GridKeeper && git pull && ./install.sh`. Your settings and history are kept.

> The installer is new. It was tested in a trial folder and with simulated boards, not yet on a fresh Pi with new boards. If something goes wrong, please open an issue with the message you see. Leave out keys, passwords and Bluetooth addresses.

## If something doesn't work
| Problem | Try |
|---|---|
| "No board found" | Another USB cable. Many only charge |
| The battery isn't listed | Close the vendor's app on every phone, and move the Pi closer |
| "Nothing heard yet" | Wait two minutes. Check that the board has power and the receiver is in the Pi |
| "Its board is heard, but it isn't reading the unit" | Close the vendor's app, and move the board closer to the battery |
| The page doesn't open | Setup, "Check everything" |

## Safety
- **Don't put the page on the internet.** To reach it from outside, use a VPN.
- After every change, Grid Keeper reads the setting back from the unit. If the page says a change wasn't confirmed, go and look.
- Don't switch off an output that powers a radio board, the Pi or your router. You'd have to turn it back on by hand. Answer the setup's questions about this carefully.
- The generator limits (1500 W) fit one small generator. Change `GEN_SAFE` in `dash.py`, and `GAS_MAX` and `GASMAX` where they appear, for yours.
- Keep the vendor's app until you trust this. Don't unbind or reset a Smart Home Panel: Grid Keeper signs in with the ID of the account it belongs to.
- A vendor firmware update can break the connection. Update one unit at a time and check the page after each.

**What goes online:** the installer downloads its parts, and if you have EcoFlow units, the setup signs in to EcoFlow once for your account's ID number. Your password isn't saved. After that, nothing is sent to anyone, unless you turn on the sun forecast: then the Pi asks [Open-Meteo](https://open-meteo.com) once an hour, and sends only your position, rounded to several miles. The town or ZIP code you type is sent once, to find that position. Weather data by Open-Meteo.com (CC BY 4.0), places by GeoNames.

## Cutting off the vendor cloud (optional)
Grid Keeper doesn't need it. Once everything works for you:
1. Update the units' firmware in the vendor's app, and set a Bluetooth code there if it offers one. The code may only stop the app, not other software nearby.
2. Give each unit a fixed address in your router, then block those addresses from the internet with a firewall rule. A rule is easy to switch off again.
3. Keep your vendor accounts, and don't unbind anything. For a later firmware update, switch the rule off, update one unit at a time, and switch it on again.

## For the more technical
<details><summary>Other countries</summary>

Set the frequency, bandwidth and power in `lora/include/link.h` to what's legal where you live, and buy boards for that band. Install [PlatformIO](https://platformio.org), then run `pio run -e node -e tbnode -e tbhub` in `lora`. Copy each `bootloader.bin`, `partitions.bin` and `firmware.bin` from `.pio/build/<name>/` over the ones in `firmware/<name>/` before `./install.sh`.
</details>

<details><summary>Where things are</summary>

- `lora/pi`: the Pi's programs. `lora_hub.py` is the radio, `dash.py` the page, `setup.py` the guided setup
- `lora/src`, `lora/include`: the boards' software. `node` Bluettis, `tbnode` Smart Panel, `tbhub` receiver
- `firmware`: the same, ready made
- On the Pi: programs in `~/lora`; settings, keys and history in `~/.power-hub`. Back that folder up and keep it private
- `~/.power-hub/layout.json`: what feeds what. For a solar changeover switch, add `"solar": [{"name": "Switch A", "to": [1, 4]}]` with the units' numbers
- `lora/pi/system/nftables.conf`: an example firewall. Put in your own network's addresses before using it, or you can lock yourself out
- Board updates over the radio: `~/pw/bin/python ~/lora/lora_hub.py update <number> ~/lora/fw/node/firmware.bin` (`tbnode` for the panel). A board that doesn't work with the new version goes back by itself
</details>

<details><summary>Android app (optional)</summary>

The page works in any browser. The app adds alerts. Put your hub's `~/.power-hub/tls.crt` in `app/res/raw/hub.crt` and its address in `app/res/values/values.xml`, get the two AndroidX jars `build.sh` names (`webkit`, `core`) into `app/lib` and the Android SDK into `~/Android`, then `./build.sh 1`. The phone version adds a WireGuard tunnel you set up on your own router. For later versions, `./publish.sh` puts them on the Pi (set up `power-hub` as its SSH name first) and the app offers the update at home. Keep the `signing` folder safe: updates only install when signed with the same key.
</details>

<details><summary>Tests</summary>

In `lora/pi`: `for t in test_*.py; do python3 $t; done`. `test_panel.py` needs a recording from your own panel.
</details>

## Thanks
- [ha-ef-ble](https://github.com/rabits/ha-ef-ble) (Apache-2.0): the EcoFlow Bluetooth protocol and key table
- [bluetti-bt-lib](https://github.com/Patrick762/bluetti-bt-lib) (MIT): the Bluetti protocol and register numbers
- [micro-ecc](https://github.com/kmackay/micro-ecc) (BSD-2-Clause), changed for the panel's curve, in `lora/lib/ecc160`

Apache-2.0 (`LICENSE`), no warranty. Other licenses are in `NOTICE`. EcoFlow, BLUETTI and their product names belong to their owners.
