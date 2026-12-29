# Supported devices

ICSee Local was developed on one camera model. Every other model is
**untested**: it may work fully, in part, or not at all, and the only
way to know is to try it. If you do, please send a
[camera report](https://github.com/hardwaytech/icsee-local/issues/new/choose),
whether it worked or not.

The model and the firmware are the ones the camera itself reports.
Home Assistant shows them under "Device info" on the camera's device
page.

## LPG-X4-ES

A solar camera with a battery, made by XiongMai (`XM530V200`), firmware
`V5.00.R02.000807B0`.

| | |
|---|---|
| Port 34567 | Answers only while the camera is awake |
| Motion alarm | `PIRAlarm`, in some of the wake-ups only: the ones the iCSee app has a notification of. 0.8 to 3 s after the port opened, as far as was measured |
| Picture on request | JPEG, 18 to 31 KB, in 0.2 to 0.45 s. Asked for right after the login, it was there 0.2 and 0.46 s after the port opened |
| Battery | Percent and charging, reported on request; 15 % when it does not know, and once 51 % between two readings of 74 % |
| Low video | H.265, 800x448, 12 pictures a second |
| High video | H.265, 2560x1440, 12 pictures a second |
| Sound | G.711 A-law, 8 kHz |
| RTSP | No |
| Web page | Port 80, only while awake; not used |
| Waking it | Over the connection it keeps to the maker's server on TCP port 6612, see [HOW_IT_WORKS.md](HOW_IT_WORKS.md#waking-a-camera). It says that it is awake after 0.4 to 0.6 s, and its port is open after 4.0 to 5.1 s |

## What was tested, and how

**On a real camera**, with test programs that send the same requests
as the integration, over two wake-ups:

- the login, the serial number, model and firmware;
- a picture, alone and while a video was running;
- the battery report;
- both video streams, alone and at the same time over two connections;
- that a held connection keeps the camera awake, for 50 seconds in one
  case and 15 in the other.

**On a real camera, over two weeks**, with an older script that watched
the port in the same way: about one wake-up in five came with a report
of a motion.

**On a real camera, over a day**, version 0.2.2, compared with the
notifications in the iCSee app: about 170 wake-ups, 8 reports of a
motion, and 9 notifications. The 8 are among the 9, and each has a
person in the picture. Two hours with a cloth in the sun in view woke
the camera 148 times and brought 3 reports. Human detection was on in
the camera's settings. How the camera reports without it was not tried.

**The integration itself on a real camera**, version 0.1.1 in Home
Assistant 2026.11.0, over seven wake-ups: adding the camera, **Awake**,
its picture, **Battery**, **Charging** and **Keep awake**. The camera
reported no motion in any of the six after it was added. From 0.1.2 to
0.2.2 every wake-up counted as one. Since then only a report does, and
it is waited for longer: 8 seconds, not 3.

**Waking a real camera**, with the integration's own code in a test
program, behind a router that redirected the camera's connection:

- it woke three times out of three when Home Assistant's side asked for
  it, took a new picture, and no motion was told;
- it woke once out of once when it was opened in the iCSee app, through
  the integration, and no motion was told;
- it said that it was awake in five wake-ups out of five during which
  it was connected, 3.4 to 3.8 seconds before its port opened. One of
  them was a motion;
- with an empty key it slept on;
- after the connection had been closed on Home Assistant's side it did
  not connect again while it slept, for the 3 minutes it was watched,
  and did when it next woke.

**Waking a real camera from Home Assistant**, version 0.2.0:

- the button **Wake up** woke it two times out of two, in 4.3 and 4.5
  seconds, and no motion was told;
- opening **Low** while it slept woke it: Home Assistant had the stream
  after 4.0 seconds, and the first whole piece of the video, over HLS,
  after 12.2. It slept again 36 seconds after the video was closed;
- the iCSee app opened it as before, through Home Assistant, and no
  motion was told;
- the maker's server it talks to was another one in 7 of 9 readings of
  the camera's setting in one evening.

**Over a weak Wi-Fi link** (-72 dBm), version 0.2.1: the picture did not
arrive within the 1.5 seconds it was waited for at 7 motions out of 14,
and 3 more visits did not work. Later versions wait longer. That was
tried against the simulated camera only. No report of a motion was
received over that link in 24 wake-ups.

What a real camera and the maker's server sent in two recordings comes
out of the integration's reader unchanged.

**With the recorded video of a real camera**, replayed by a simulated
one: both streams through the integration's video server, read by
`ffmpeg`.

**Against a simulated camera only** (the test suite in `tests/`):

- the integration's own watch, from the wake-up to the end of the
  visit, and **Keep awake**;
- what happens at a refused login and at another camera's address.

**Not tried yet:**

- several real cameras that are woken over one rule in the router;
- how the videos of a real camera play in different browsers;
- **Reconfigure** on a real camera;
- how a camera reports a motion while a connection is held for longer;
- a camera with a password that was changed in the iCSee app;
- cameras with two lenses, with pan and tilt, or with a mobile network
  card.

## Other models

For an untested camera to work, it has to do what this one does:

| What the integration relies on | What happens without it |
|---|---|
| It answers on TCP port 34567 when it wakes | **Add device** waits in vain |
| It takes a login with its user and password there | **Add device** says the login was refused, or that it did not work |
| It reports a motion as `PIRAlarm`, `HumanDetect`, `appEventHumanDetectAlarm`, `MotionDetect` or `VideoMotion` | **Motion** never turns on. **Awake** still does, at every wake-up |
| It takes a picture on request (`OPSNAP`) | **Motion picture** stays unknown, and **Low** and **High** show nothing while it sleeps |
| It reports its battery (`Dev.ElectCapacity`) | **Battery** and **Charging** stay unknown |
| Its video is H.264 or H.265 | **Low** and **High** do not play |
| It keeps a connection to the maker on TCP port 6612 | It cannot be [woken from Home Assistant](README.md#waking-a-camera-from-home-assistant). Everything else works |

A camera of the iCSee app that is always on, with a power supply, is
awake all the time for this integration: it would be visited once, at
the start, and its motions would not be noticed. This integration is
not for those.

Adding an untested camera is safe to try: the integration logs in once
and writes nothing to it.
