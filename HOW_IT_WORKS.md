# How it works

How Home Assistant notices a camera that sleeps, what the two say to
each other, and what that means for security. The last part is for
whoever wants to change the code.

- [The short version](#the-short-version)
- [Noticing a wake-up](#noticing-a-wake-up)
- [A visit](#a-visit)
- [Keeping a camera awake](#keeping-a-camera-awake)
- [The video](#the-video)
- [Waking a camera](#waking-a-camera)
- [Security model](#security-model)
- [The protocol](#the-protocol)
- [The code](#the-code)

## The short version

```
Home Assistant ──► camera, TCP port 34567, twice a second (*)
   │
   ├── no answer: it sleeps
   │
   └── it answers: it woke ──► Awake
         one login, a picture, the battery
         a wait for its alarm ──► Motion picture, Motion
         then the connection is closed, and the camera sleeps again

(*) or not at all, if the camera can be woken from Home Assistant:
    then it says itself when it wakes
```

- **Home Assistant connects to the camera**, never the other way
  round.
- **Nothing is ever written to a camera.** No setting is changed.
- **The integration contacts nothing but your cameras.** It has no
  dependency outside Home Assistant and makes no connection to the
  internet.

There is one exception to the first and the last, which you have to
turn on: [waking a camera](#waking-a-camera).

## Noticing a wake-up

A solar camera has a small motion sensor (PIR) that stays on while the
rest of it sleeps. Something warm that moves wakes the camera, it stays
awake for about 14 seconds, and only then does its port answer. So a
port that opens is the first sign that something happened.

**It is not a motion yet.** The camera looks again once it is awake, and
sends a motion alarm in some of the wake-ups only: in 114 of 601 visits
of one camera in two weeks. On another one, a day's alarms were compared
with the notifications in the iCSee app. The 8 alarms that were received
were 8 of the app's 9 notifications, all with a person in the picture,
while the camera woke about 170 times. The ninth was probably sent when
nobody was listening: the visits lasted 3 seconds then, and subscribed
to the alarms after the picture. Up to version 0.2.2 every wake-up was
told as a motion.

`watcher.py` tries the port of each camera, waits half a second for an
answer and tries again. A sleeping camera
does not notice: its network chip answers a ping by itself, and
nothing answers a TCP connection.

A camera counts as asleep again after 5 seconds without an answer,
since a single try fails now and then during a wake-up.

**A camera that is set up to be [woken](#waking-a-camera) says it
itself.** Its own connection then comes to Home Assistant, and over it
the camera tells when it wakes and when it falls asleep. So its port is
left alone, but for the about 3.5 seconds between that message and the
moment the port opens. The port is tried as above only while that
connection is not there: for a camera without the option, and after a
restart of Home Assistant until the camera has connected again.

## A visit

One wake-up is one visit, with one login:

1. **The login.** A login the camera refuses is never sent again: see
   [The camera's password](#the-cameras-password).
2. **The subscription to alarms.** The camera sends its motion alarm,
   if it sends one, only to whoever is subscribed by then: 0.8 to 3
   seconds after its port opened, as far as was measured, and maybe
   later.
3. **A picture**, at once. The camera takes about 0.2 seconds to answer
   any request, and what woke it does not wait. If none comes within 1.5
   seconds, the visit goes on, and the picture is kept when it comes.
4. **The serial number** has to be the one that was set up. Addresses
   change hands: the picture of another camera is thrown away, and the
   camera is left alone. An alarm that came before the camera is known
   to be the right one is told now.
5. **The battery.** It could be read like a setting, but what is
   stored there is often wrong. The camera is asked to report it
   instead. The report is far off now and then too (74, 51 and 74 % at
   three wake-ups in a row), so what is shown is the middle one of the
   last three, if another one agrees with it or all three go the same
   way.
6. **The wait for the alarm**, until 8 seconds after the port opened.
   When it comes, the picture taken before is shown as the one of the
   motion and then the motion is told, in this order, so that an
   automation that starts with the motion finds the picture there.
   Another picture is taken at that moment. The connection is closed 2
   seconds after the alarm, or when the 8 seconds are over. The camera
   is awake for longer than that anyway: 14.0 seconds on average with
   visits of 4 to 5 seconds, and 13.8 with visits of 3.

If three logins in a row fail without being refused, the next is tried
an hour later.

## Keeping a camera awake

A connection somebody is logged in over keeps the camera awake: one was
held for 50 seconds without a break. When it was closed, the camera
slept at once in one case and after 1.6 seconds in another.

So the connection is simply not closed while **Keep awake** is on or
someone looks at the pictures, and a video keeps the camera awake by
itself. All of it ends after 5 minutes, and the camera is then left
alone until it has slept, because every second awake costs battery. If
it can be [woken](#waking-a-camera), opening its video does not wake it
for an hour after that. The button **Wake up** ends both.

## The video

The cameras serve no video that Home Assistant's players understand:
the RTSP port is closed, and the video comes over their own protocol.

- `dvrip.py` puts the camera's frames together again;
- `video.py` shares one connection between everyone who looks at a
  stream, and gives each frame its time, since the camera sends no
  usable one;
- `rtsp.py` is a small RTSP server that hands the frames to Home
  Assistant's players. Nothing is converted, only repacked: 14 seconds
  of the full-size stream took 0.35 seconds of processor time on a
  computer.

Each stream has a connection of its own, and both can be open at the
same time.

## Waking a camera

This is optional, and off unless you turn it on. How to set it up is in
the [README](README.md#waking-a-camera-from-home-assistant).

A sleeping camera answers nothing, but its network chip keeps one TCP
connection open to a server of the maker, on port 6612. The iCSee app
wakes the camera through that server. If the router sends the
connection to Home Assistant instead, `heartbeat.py` is at its other
end.

- **The camera is answered here**, at once, with the same bytes the
  maker's server sends. So Home Assistant can wake it also when the
  maker's server cannot be reached.
- **Everything the camera says is passed on** to the maker's server
  over a second connection, unchanged, and what that server says is
  passed on to the camera, except for the two answers it has already.
  The app's request to wake the camera is one of those messages, so the
  app goes on working.
- **Which server the camera meant** is lost when the router redirects
  the connection. The camera has the address in a setting
  (`NetWork.HeartBeatServCfg`), which is read at each wake-up and kept
  with the entry. It is another one after most wake-ups. Only an
  address on the internet is accepted.
- **A camera that is not set up to be woken is not passed on.** Which
  server it meant is not known, since its settings cannot be read. So
  the router's rule must leave it out.
- **Every connection and every request to wake a camera is
  [logged](README.md#seeing-who-connects).**

### The messages

Each has 4 letters, the length of its body (2 bytes, low byte first),
6 more bytes that are the text `000000` in all but one, and the body.
Some are filled up with zeros. The serial number and the key take 16
bytes each.

| | From | Body | |
|---|---|---|---|
| `M1GQ` | camera | 48 | First on every connection: its serial number twice, and a key it makes anew each time |
| `M1GP` | server | 36, filled up to 52 in all | The serial number, 120 (8 bytes) and `Success OK`. 120 is how many seconds to leave between two reports |
| `M1RQ` | camera | 72 | The serial number twice, and the address of another server of the maker, as text. Sent twice |
| `M1RP` | server | 36 | The serial number, 4 zeros and `Success OK` |
| `M1HB` | camera | 50, filled up to 64 in all | A report: the serial number and a few numbers. The last 2 of the 6 bytes in front say whether it is awake (1) or asleep (0). Sent every 120 seconds, and when it wakes or falls asleep. Not answered |
| `M1WQ` | server | 16, filled up to 64 in all | **Wake up.** The body is the key of this connection's `M1GQ` |

On the camera that was tried, `M1WQ` with its key woke it after about
0.5 seconds, and port 34567 was open 4 to 5 seconds after the message.
In five wake-ups out of five during which it was connected, one of
them a motion, it said that it was awake 3.4 to 3.8 seconds before its
port opened.
With an empty key nothing happened. After such a wake-up the camera
closes the connection and makes a new one, with a new key.

When Home Assistant closed the connection, that camera did not make a
new one while it slept, for the 3 minutes it was watched. It did when
it next woke.

### What does not work

- **The app's request on the local network.** The app also sends an
  `M1WQ` without a key to UDP port 4569, about ten times a second. The
  cameras that were tried slept on: as a broadcast from inside their own
  network, sent straight to them, and with the right key in it.
- **Another server of the maker.** A sleeping camera was connected to
  one that another camera used. The server answered it, but when the
  app opened the camera, no `M1WQ` came. That was tried once.
- **A search request** to UDP ports 34569 and 34571.
- **Making the camera connect to Home Assistant by a setting.** It has
  one for the maker's directory of servers (`NetWork.NetPubCfgDomain`).
  It takes another address there and keeps it, but does not use it.
  That is why the router has to help. This integration writes no
  setting.

## Security model

### What is exposed

- **No port is opened on your network**, unless you turn on waking a
  camera. The video server listens on `127.0.0.1` only, which other
  machines cannot reach.
- **With waking turned on for a camera, TCP port 6612 is open** on
  every address of the machine. A connection that does not begin with
  the serial number of such a camera is closed without an answer.
  Whoever is on your network and knows that number can pretend to be
  the camera: Home Assistant then cannot wake it, and what they say is
  passed on to the maker's server. They get no password, no picture and
  no video. Do not open this port to the internet.
- **A stream's address holds a random word**, made anew at every start
  of Home Assistant. Another program on the same machine has to know
  it to open the stream. No address holds a camera's password.

### The camera's password

- **It is stored in the camera's entry**, which Home Assistant keeps
  in its own storage in plain text, as it keeps every integration's
  credentials. It is therefore in every Home Assistant backup.
- **It is never shown.** It is in no entity state or attribute and in
  no log line, and no dialog shows a stored one.
- **It is not sent as it is.** The login carries a digest of it. That
  digest is short, is the same every time and is made with MD5, which
  is what the cameras' protocol uses. Whoever records a login on your
  network can use the digest to log in to the camera. So keep the
  camera's password different from every other one you have.
- **It is sent once per attempt.** A login a camera refused in a
  dialog is not sent again for 30 minutes, and after three refused
  logins nothing is sent to that address until the 30 minutes are
  over. A login an entry holds and the camera refuses is not sent
  again until it is changed or Home Assistant restarts.
- **Only an administrator** can add or change a camera.

### What travels in the clear

Nothing between the camera and Home Assistant is encrypted: not the
login's digest, not the pictures, not the video. That is how these
cameras speak on a local network.

To report a security problem, see [SECURITY.md](SECURITY.md).

### What goes to the internet

Nothing, unless you turn on waking a camera. Then what the camera says
on that one connection is passed on to the maker's server, as the
camera would have sent it itself: its serial number, a key for this
connection, whether it sleeps, and a few numbers such as the strength
of its Wi-Fi signal. Home Assistant adds nothing to it. The camera's
password and its pictures are not part of it.

## The protocol

The cameras speak a protocol known as DVRIP or Sofia, on TCP port
34567. The first lines of `dvrip.py` describe the packets and the
messages that are used. What was learned from a real camera
(LPG-X4-ES):

- **The claim before a video** can be answered with an error (103),
  and the video comes all the same.
- **The size of a picture does not fit its header.** The width of the
  large stream is cut off there, so the players take the size from the
  video itself.
- **The pictures a second** are in the lower five bits of their byte.
  The upper three hold something else on the smaller stream.
- **The battery report** comes as message 2024, right after the answer
  to the request (1611). `electable` in it is 0 for not charging, 1
  for charging, 2 for full and 3 for unknown. With 3 the percentage is
  not a real one, often 15, and the same 15 was seen with 0 as well: a
  minute later the camera said 77. So 15 is never believed.
- **A picture can be taken while a video runs**, over the same
  connection.
- **A key picture comes every 2 seconds** in both streams.
- **The sound** is G.711 (A-law), 8 kHz.

## The code

| Module | What it does | Needs Home Assistant |
|---|---|---|
| `dvrip.py` | The protocol: packets, login, requests, alarms, frames | No |
| `watcher.py` | Notices a wake-up, makes the visits, keeps a camera awake | No |
| `video.py` | Shares a stream between its viewers | No |
| `rtsp.py` | The video server on localhost | No |
| `heartbeat.py` | Wakes a camera, and passes its connection on to the maker. Optional | No |
| `__init__.py` | The hub the entries share, devices, set-up | Yes |
| `config_flow.py` | Add device, Reconfigure and the option | Yes |
| `entity.py`, `camera.py`, `image.py`, `binary_sensor.py`, `sensor.py`, `switch.py`, `button.py` | The entities | Yes |

The five modules that do not need Home Assistant are tested with
Python alone, against a stand-in camera on localhost
(`tests/protocol`). No test reaches a real camera.
