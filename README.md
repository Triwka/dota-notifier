# Dota 2 Match Found Notifier

![banner](banner.png)

A tiny Windows tool for people whose Dota 2 queue takes forever. Leave Dota in
the background, go do something useful, and get a **push notification on your
phone the second a match is found** - with a screenshot of the game and two
buttons that actually control Dota from the phone: **Accept** and **Requeue**.

No memory reading. No injection. No overlays. Just public Windows APIs.

```
   Dota 2 (background)                Your PC                        Your phone
   ------------------                 -------                        ----------
   match found       -->   taskbar flash (HSHELL_FLASH)   -->   ntfy push with
   game flashes                                            screenshot of Dota
   its taskbar button                                      + [Accept] [Requeue]
                                                                     |
   click in Dota     <--   SetCursorPos + mouse_event     <---  button tap
   (Accept/Requeue)        (calibrated fractions)               (HTTP action)
```

## Why

- Searching for a match takes ages. Alt-tabbing to check is annoying.
- The game *already* flashes its taskbar button when a match is found while
  Dota is in the background. This tool simply listens for that flash.
- "Accept" is just one button. If you are away from the PC, a regular remote
  desktop is overkill - you only need two buttons and a picture.

## Features

| Feature | Details |
|---|---|
| Match detection | Windows shell hook `RegisterShellHookWindow` -> `HSHELL_FLASH` from `dota2.exe` |
| No false alarms on launch | Flashes during the first `startup_grace` seconds (default 120 s) after Dota starts are ignored |
| Phone push | [ntfy](https://ntfy.sh) (free, no account), optional Telegram bot and MAX bot |
| Screenshot | JPEG of the Dota window (falls back to full screen), ~50 KB, attached to the push (Pillow) |
| Remote buttons | `Accept` and `Requeue` - ntfy HTTP action buttons; the PC listens on a private command topic and clicks Dota for you |
| Clean topic | The notification deletes itself from ntfy after a button is tapped (or when the next one arrives). No "button clicked" replies are sent back |
| PC alarm (optional) | Topmost flashing popup + looping alarm sound; off by default (phone only) |
| Calibration | `--calibrate` records button positions as fractions of the Dota client area, so it survives window moves and resolution changes |
| Autostart | `--install-autostart` creates a Startup shortcut; `--elevated-task` makes it run as admin at logon (needed when Dota itself runs elevated) |
| Startup grace, cooldowns, debug | `--debug`, `--cooldown`, `--timeout`, `--no-sound`, `--sound-file` |

## Requirements

- Windows 10 or 11
- Python 3.9+ (python.org build; `pythonw.exe` is used for the background run)
- Pillow (`pip install pillow`) - only for JPEG screenshots
- Internet access to ntfy.sh (or your own ntfy server)
- The ntfy app on your phone (Android / iOS), subscribe to your topic

Русская инструкция: [README.ru.md](README.ru.md)

## Easiest install (one click)

1. Download the repo as ZIP (Code -> Download ZIP) and unpack it to a permanent folder, e.g. `C:\DotaNotifier`.
2. Double-click **`install.bat`**. It finds (or installs via winget) Python 3.9+, installs Pillow, generates a secret ntfy topic and sends a test push, enables autostart, and starts the tool in the background. The topic is copied to your clipboard.
3. On your phone install the free **ntfy** app and subscribe to that topic.

Options for `install.ps1`: `-Topic name`, `-NoAutostart`, `-NoStart`, `-SkipPip`.

## Quick start (manual)

```powershell
git clone https://github.com/Triwka/dota-notifier
cd dota-notifier

pip install pillow
python dota_notifier.py --ntfy-setup my_secret_dota_topic_9f3a
# -> saves the topic to config.json and sends a test push to your phone

python dota_notifier.py --test
# -> sends "Match found!" with the screenshot right now (no real match needed)

python dota_notifier.py
# -> runs in the console; leave it running while you play
```

A random private command topic (`<topic>_cmd_<16 hex>`) is generated on the
first run and stored in `config.json`. Keep it secret - it is the "remote
control" channel of your PC.

### Run in the background

Use `start.bat` (runs `pythonw.exe -X utf8 dota_notifier.py` with no console
window), or install autostart:

```powershell
python dota_notifier.py --install-autostart
```

If Dota 2 is running as administrator (or you want clicks to work in an
elevated game), create the logon task with highest privileges from an admin
console:

```powershell
python dota_notifier.py --install-autostart --elevated-task
# removes the Startup shortcut and creates scheduled task "DotaNotifier"
# (ONLOGON, /RL HIGHEST). Remove with --uninstall-autostart
```

## Phone buttons: calibration

The click position is stored as fractions of the Dota **client area**. Defaults
are in `DEFAULT_POINTS`, but the accept dialog and the requeue button depend
on your resolution and HUD. Calibrate once while Dota is open:

```powershell
# Hover the mouse over the ACCEPT button in Dota within 6 seconds
python dota_notifier.py --calibrate accept

# Hover over the "Find another match" / requeue button
python dota_notifier.py --calibrate requeue
```

Check that the clicks land where they should:

```powershell
python dota_notifier.py --press requeue
```

`--press` brings Dota to the front, clicks once, restores your previous
window (or minimizes Dota again if it was minimized) and exits.

> Note: the default points were calibrated on one 16:9 setup. Recalibrate on
> yours, especially if you use a custom HUD, widescreen, or 4:3.

## How the remote control works

1. The "Match found!" ntfy message carries two `http` action buttons. Tapping
   one sends `accept` or `requeue` to the private command topic.
2. The PC has a background thread subscribed to that topic (`_cmd_loop`).
3. On `accept` / `requeue`:
   - Dota is brought to the foreground (`ShowWindow(SW_RESTORE)` if minimized,
     `SetForegroundWindow`), the calibrated point is clicked with
     `SetCursorPos` + `mouse_event`.
   - After 0.4 s the previous window gets focus back (or Dota is minimized
     again with `SW_SHOWMINNOACTIVE`), so the game keeps flashing and the next
     notification still works.
   - The notification is deleted from ntfy (`DELETE /<topic>/<id>`), keeping
     the topic clean. Nothing is posted back to the phone.
4. `Accept` is only honoured for `cmd_window` seconds (default 90) after the
   last match-found trigger. `Requeue` always works.

## Configuration (`config.json`)

`config.json` sits next to `dota_notifier.py`; it is created automatically.
Do not commit your real file - it contains your topics and bot tokens.

| Key | Meaning |
|---|---|
| `ntfy_topic` | Public topic your phone subscribes to |
| `ntfy_cmd_topic` | Private command topic (auto-generated) |
| `ntfy_server` | ntfy server, default `https://ntfy.sh` |
| `points.accept`, `points.requeue`, `points.decline` | Click coordinates as `[fx, fy]` fractions of the Dota client area |
| `screenshot` | `true` (default) - attach a JPEG screenshot to the ntfy push |
| `screenshot_delay` | Seconds to wait after the match is found before taking the screenshot (default 6); the match-found screen needs a moment to load |
| `local_alert` | `false` (default) - show the flashing PC popup and play the alarm; enable with `--local-alert` or `"local_alert": true` |
| `startup_grace` | Seconds after Dota starts during which flashes are ignored (default 120) |
| `cmd_window` | Seconds during which `accept` is still accepted after a notification (default 90) |
| `tg_token`, `tg_chat_id` | Optional Telegram bot (text only, no buttons) |
| `max_token`, `max_user_id` | Optional MAX bot (text only, no buttons) |

Environment variables `NTFY_TOPIC`, `MAX_BOT_TOKEN`, `MAX_USER_ID` override
the file.

## Telegram / MAX (optional)

Text notifications only; the interactive buttons are an ntfy feature.

```powershell
python dota_notifier.py --tg-setup 123456:ABC...   # then send /start to the bot
python dota_notifier.py --max-setup <token>        # then message the bot
```

## Command line reference

```
--process PROCESS          process name(s), comma-separated (default dota2.exe)
--cooldown SECONDS         minimum seconds between notifications (default 12)
--timeout SECONDS          local popup autoclose (default 45)
--no-sound                 no alarm sound
--sound-file PATH          custom WAV alarm
--test                     send a test notification right after start
--ntfy-setup TOPIC         save ntfy topic + send test push
--tg-setup TOKEN           Telegram bot setup
--max-setup TOKEN          MAX bot setup
--debug                    log flashes of all windows
--calibrate {accept,decline,requeue} [--delay SECONDS]
--press {accept,decline,requeue}
--no-ntfy                  disable phone push
--local-alert              show the flashing PC popup + alarm
--no-screenshot            ntfy push without a screenshot
--screenshot-delay SECONDS seconds to wait before the screenshot (default 6)
--install-autostart [--elevated-task]
--uninstall-autostart
```

## Known limitations and honest notes

- The PC must be on, Dota must be running, and the Windows session must be
  unlocked for the clicks to work.
- The tool does not know Dota's internal state. It reacts to the window flash,
  which is exactly what Dota does when a match is found in the background.
  If a future Dota update stops flashing the taskbar button, detection stops
  too - run with `--debug` to check whether `dota2.exe` flashes.
- Because "Accept" is a screen click, you need to recalibrate after changing
  resolution, aspect ratio, or HUD scale (the position may shift).
- ntfy free tier: message attachments expire after 3 hours, that is fine for a
  match-ready notification.
- The screenshot is of the game window only, not your whole desktop.
- Calibration is per-PC. The defaults were measured on one 16:9 setup, and
  the click has not been verified in every live match yet - treat `--press`
  and `--calibrate` as part of the setup.
- Use at your own risk. It is a convenience tool, not a cheat: it does not read
  or modify game memory and does not automate gameplay.

## Project layout

```
dota_notifier.py   single-file app (stdlib + Pillow for JPEG)
config.json        created on first run (topics, points, options)
start.bat          background launch with pythonw
install.bat        double-click installer (runs install.ps1)
install.ps1        one-shot setup (Python, deps, ntfy topic, autostart, start)
README.ru.md       Russian guide
requirements.txt   pillow
README.md          this file
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| No notification at all | Run `python dota_notifier.py --debug` and look for "flash: dota2.exe" lines; make sure the phone is subscribed to `ntfy_topic` |
| Phone gets the push, buttons do nothing | Recalibrate `accept` / `requeue`; on Windows 11 try `--elevated-task` |
| Clicks land in the wrong place | Calibrate again at your actual resolution; check `points` in `config.json` |
| Notification arrives on Dota startup | Increase `startup_grace` in `config.json` (it should already ignore the first 120 s) |
| ntfy topic is noisy | The message is deleted automatically after a tap; the small `message_delete` event is normal ntfy bookkeeping |
| Screenshot is missing | `pip install pillow`; the push still arrives without the picture |
| Screenshot shows the loading screen or an empty menu | Increase `screenshot_delay` in `config.json` (or pass `--screenshot-delay N`); the push itself is delayed by the same amount |

## License

MIT. Do whatever you want, no warranty.
