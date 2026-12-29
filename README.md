Please report any [issues](https://github.com/hardwaytech/icsee-local/issues) and feel free to raise [pull requests](https://github.com/hardwaytech/icsee-local/pulls).

# ICSee Local

This is a Home Assistant integration for the solar and battery cameras
of the iCSee app that works over your own network, without going via
the cloud.

These cameras sleep almost all the time and answer nothing while they
do. When something moves in front of one, it wakes for a few seconds.
ICSee Local notices that within about a second, takes a picture, reads
the battery and waits for the camera to say that it saw a motion. Then
it lets the camera sleep again.

For each camera you add, you get:

- **Motion**: on when the camera reports a motion, as the iCSee app is
  told it.
- **Awake**: on while the camera is awake, whatever woke it.
- **Motion picture**: the picture of the last motion, taken as soon as
  the camera wakes.
- **Low and High**: its two live video streams, while it is awake.
- **Keep awake**: a switch that keeps the camera awake once it woke,
  so that there is time to look at the video.
- **Battery and Charging**, and when it last moved and woke.
- **Wake up**, if you set it up: a button that wakes the camera. Then
  opening the video wakes it too.

**A sleeping camera cannot simply be woken over the network**: it
answers nothing. It does keep one connection open to its maker, and it
can be woken over that one, if your router can send it to Home
Assistant. This is optional, and everything else works without it. See
[Waking a camera from Home Assistant](#waking-a-camera-from-home-assistant).

Your cameras stay set up in the iCSee app, and keep talking to the
maker's service as before. So this should not be seen as a security
measure.

This project is not affiliated with, endorsed by or supported by the
makers of iCSee or of the cameras.

---

## Status

This is a first version. It was tried on one camera model: adding the
camera, its wake-ups, pictures and battery work there. The rest is
tested inside Home Assistant against a simulated camera. What was tried
on what is in [DEVICES.md](DEVICES.md).

| Model | Motion | Picture | Battery | Low video | High video |
|---|---|---|---|---|---|
| **LPG-X4-ES** | Yes | Yes | Yes | H.265, 800x448 | H.265, 2560x1440 |

Every other model is untested. Cameras of the iCSee app are made by
XiongMai and sold under many names, so others are likely to work:
please [tell us](https://github.com/hardwaytech/icsee-local/issues/new/choose)
how yours behaves.

## Requirements

- **Home Assistant 2026.11 or later.** The tests pass on 2026.11.0
  and 2026.12.3.
- **A camera that is already working in the iCSee app**, with its user
  and its own password.
- **A fixed address for the camera.** Reserve its IP address in your
  router: Home Assistant finds the camera by it.
- **Home Assistant has to reach the camera on TCP port 34567.** On a
  single home network this is already the case.

## Installation

Open **Settings > Marketplace**, choose **Add from link** and enter
`hardwaytech/icsee-local`. If Home Assistant asks for a restart after
installing, restart it.

To install by hand, copy the folder `custom_components/icsee_local`
into the `custom_components` folder of your Home Assistant
configuration and restart Home Assistant.

## Configuration

Go to **Settings > Devices & services**, press **Add integration** and
choose **ICSee Local**. For the cameras after the first, use **Add
device** on the integration's page. There is nothing to write in YAML.

### Adding a camera

The dialog asks for three things.

#### host

&nbsp;&nbsp;&nbsp;&nbsp;_(string) (Required)_ The camera's IP address on your network. Your router shows it.

#### user

&nbsp;&nbsp;&nbsp;&nbsp;_(string) (Required)_ The camera's user. `admin` is filled in, and is right unless another user was made on the camera.

#### password

&nbsp;&nbsp;&nbsp;&nbsp;_(string) (Optional)_ The camera's own password, as set in the iCSee app. It is not the password of your iCSee account. Leave it empty if the camera has none.

**Then you wake the camera.** After you submit, the dialog waits up to
5 minutes for the camera to wake. Walk in front of it, or open its live
video in the iCSee app. When it wakes, Home Assistant logs in once,
reads its serial number, model and firmware, and makes its entry. It
then asks for the device's name and area.

**A wrong password is sent only once.** A camera locks its account
after a few wrong logins in a row, so a login that the camera refused
is not sent again for 30 minutes, whatever you type, and after three
refused logins nothing is sent to that address until the 30 minutes
are over.

### Changing a camera

Choose **Reconfigure** in the menu of the camera's entry for a new
address, a new password, or the address of the camera that replaced
it. An empty password field keeps the one there is. The camera has to
wake once, as when it was added. The device, its area and its entities
stay.

When a camera refuses the login of its entry, Home Assistant asks for
the right one by itself.

### Removing a camera

Delete the camera's entry. Its device and entities go with it. Nothing
was ever changed on the camera, so nothing has to be undone there.

## What each camera gets

One entry and one device per camera, with eleven entities, or twelve
with **Wake up**. For a device named "Camera Porch":

| Entity | Example id | What it is |
|---|---|---|
| **Low** | `camera.camera_porch_low` | The smaller video stream |
| **High** | `camera.camera_porch_high` | The full-size video stream |
| **Motion picture** | `image.camera_porch_motion_picture` | The picture of the last motion |
| **Motion** | `binary_sensor.camera_porch_motion` | On when the camera reports a motion, and for a minute after |
| **Awake** | `binary_sensor.camera_porch_awake` | On while the camera is awake |
| **Charging** | `binary_sensor.camera_porch_charging` | On while the sun charges the battery |
| **Battery** | `sensor.camera_porch_battery` | In percent. A new number is shown once a second wake-up confirms it |
| **Last motion** | `sensor.camera_porch_last_motion` | When something last moved |
| **Last wake-up** | `sensor.camera_porch_last_wake_up` | When it last woke |
| **IP** | `sensor.camera_porch_ip` | The address it was set up with |
| **Keep awake** | `switch.camera_porch_keep_awake` | Keeps the camera awake once it woke |
| **Wake up** | `button.camera_porch_wake_up` | Wakes the camera. Only if you [set that up](#waking-a-camera-from-home-assistant) |

The model, the firmware and the serial number are under "Device info"
on the device's page.

Each one in detail, with example automations, is in
[ENTITIES.md](ENTITIES.md).

### Motion or Awake?

Use **Motion** in your automations. It turns on when the camera reports
a motion, and stays on for a minute after the last one. It is the same
report the iCSee app makes a notification of, so the two should agree.

**Awake** turns on at every wake-up, and there are many more of those.
The camera's motion sensor wakes it for anything warm that moves: one
camera woke 148 times in two hours for a cloth in the sun, and reported
3 motions, each with a person in the picture. Opening the camera in the
iCSee app wakes it too, and is no motion either.

Two motions less than a minute apart turn **Motion** on once. For an
automation that has to run at each of them, use **Last motion**: it
changes every time.

## Looking at the video

There is video only while the camera is awake, which by itself lasts
seconds. To have time to look:

1. Turn on **Keep awake**. Nothing happens while the camera sleeps.
2. The next time it wakes, by itself, by someone walking past or
   because the iCSee app opened it, Home Assistant keeps it awake.
3. Open **Low** or **High**.

If the camera can be [woken from Home Assistant](#waking-a-camera-from-home-assistant),
just open **Low** or **High**: that wakes it, which takes 4 to 5
seconds, and the video starts some seconds after that. When it was
tried, it took 12 seconds in all.

Looking at the video keeps the camera awake too. While it sleeps, both
show the last picture the camera took.

**This uses the battery up**, so the camera is let go after 5 minutes,
and **Keep awake** turns itself off then. For the same reason, do not
leave a live view open on a wall tablet: it would keep the camera awake
for 5 minutes at each wake-up.

Both streams are H.265. A browser that cannot play H.265 shows no
video for them.

## Waking a camera from Home Assistant

**This is optional.** Without it, everything else described here works.
With it:

- the button **Wake up** wakes the camera, which takes about 5 seconds,
  and **Low** and **High** then show a new picture;
- opening **Low** or **High** wakes the camera;
- the camera itself tells Home Assistant when it wakes and when it falls
  asleep, so Home Assistant no longer tries its port all day.

### How it works

Asleep, a camera answers nothing, but it keeps one connection open to a
server of its maker, on TCP port 6612. The iCSee app wakes the camera
through that server. If your router sends this connection to Home
Assistant instead, Home Assistant can wake the camera the same way.

```
before:  camera ──► router ──► the maker's server ◄── iCSee app
after:   camera ──► router ──► Home Assistant ──► the maker's server ◄── iCSee app
```

Home Assistant passes on everything the two say to each other, so the
app still wakes the camera. Nothing is changed on the camera.

### What you need

- **A router that can redirect a connection that goes out.** The name
  is "destination NAT", "DNAT" or "port redirect" for traffic from your
  network to the internet. Routers made for it (OpenWrt, OPNsense,
  pfSense, MikroTik, UniFi) have it. Most routers from an internet
  provider do not: their "port forwarding" is only for connections that
  come in.
- **A fixed address for the camera and for Home Assistant**, reserved
  in the router.
- **The camera has to reach Home Assistant on TCP port 6612.** If the
  two are on separate networks, the firewall between them must allow
  it. If Home Assistant runs in a container without the host's network,
  publish the port.

### Setting it up

1. **Turn the option on.** On the integration's page, choose
   **Configure** in the menu of the camera's entry and turn on **Wake
   the camera from Home Assistant**. The button **Wake up** appears,
   and is unavailable for now.
2. **Let the camera wake once**: walk in front of it, or open it in the
   iCSee app. Home Assistant then asks the camera which server of the
   maker it talks to. Without this the app cannot wake the camera after
   the next step.
3. **Add the rule to your router.** One rule is enough for all your
   cameras, and Home Assistant tells them apart by itself:

   | | |
   |---|---|
   | Kind | Destination NAT |
   | Protocol | TCP |
   | From | the addresses of your cameras, any port |
   | To | any address, port 6612 |
   | Send it to | Home Assistant's address, port 6612 |

   **Always fill in "From".** Home Assistant itself connects to the
   maker's server on this port, and a rule for everyone would send that
   back to Home Assistant. If your cameras are on a network without
   Home Assistant, that whole network can stand there: then the rule
   does not depend on the address of a camera.

   **Leave "To" open.** The maker moves a camera from one of its servers
   to another, often from one wake-up to the next, so a rule for the
   address you see today stops working soon.

   **Only cameras with the option turned on may be in the rule.** Any
   other gets no answer from Home Assistant, and then the iCSee app
   cannot wake it.
4. **Make the camera connect anew.** It keeps the connection it has,
   also over several wake-ups, and a new rule does not touch that one.
   What worked: block the camera's outgoing TCP port 6612 in the
   router's firewall, let the camera wake once more, then remove the
   block. Restarting the router should do as well, but was not tried.
5. **Check it.** **Wake up** becomes available when the camera has
   connected. Press it: about 5 seconds later **Awake** turns on. Then
   wait until the camera sleeps, and open it in the iCSee app.

On a router that runs Linux, the rule looks like this, with the
camera at `192.0.2.21` and Home Assistant at `198.51.100.10`:

```sh
iptables -t nat -A PREROUTING -s 192.0.2.21 -p tcp --dport 6612 -j DNAT --to-destination 198.51.100.10:6612
```

**If the camera and Home Assistant are on the same network**, this
rule alone is not enough: Home Assistant's answer would go straight to
the camera, which does not expect it from there. The router then also
has to put its own address on these connections ("source NAT",
"masquerade", or "NAT reflection"):

```sh
iptables -t nat -A POSTROUTING -s 192.0.2.21 -d 192.0.2.10 -p tcp --dport 6612 -j MASQUERADE
```

What was tried: a rule like the one in the table on a UniFi gateway,
first for the address of one camera and then for the cameras' whole
network, with Home Assistant on another network. The button, opening the
video and the iCSee app all woke the camera. Not tried yet: several
cameras at once, and the two commands above.

### Seeing who connects

Home Assistant's log gets a line for every connection of a camera and
for every request to wake one, with the address of the camera and the
maker's server. These lines have the level "info", which Home Assistant
does not show unless you ask for it in `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.icsee_local.heartbeat: info
```

They look like this:

```
Camera Porch connected from 192.0.2.21 and can be woken. The maker's server it is passed on to: 203.0.113.7
Camera Porch uses the maker's server 203.0.113.9 now
The iCSee app wakes camera Porch, through the maker's server 203.0.113.9
Home Assistant wakes camera Porch
A camera that is not set up to be woken connected from 192.0.2.22, and was let go. The iCSee app cannot wake it while the router sends its connection here
```

**"Uses the maker's server" is the one the camera itself chose**, which
Home Assistant reads from the camera while it is awake. For a camera
without the option it is not known: the router's rule replaces the
address before the connection gets to Home Assistant.

### Good to know

- **While Home Assistant is off, the iCSee app cannot wake any camera
  in the rule.** The cameras still wake at a motion.
- **After a restart of Home Assistant, the camera may have to wake once
  by itself** before Home Assistant or the app can wake it again. The
  camera that was tried did not connect again while it slept, for the 3
  minutes it was watched, and did so as soon as something moved.
- **It uses the battery.** The camera is let go after 5 minutes. After
  that, opening the video does not wake it for an hour, so that a page
  left open does not wake it all day. **Wake up** still does.
- **A dashboard card that plays the video by itself** wakes the camera
  every time the page is opened. Use a card that shows the picture and
  opens the video when you press it.
- **To undo it**, remove the rule from the router and turn the option
  off. The camera goes back to the maker's server when it next connects.

### When it does not work

| What you see | What to do |
|---|---|
| **Wake up** stays unavailable | The camera has not connected. After a restart of Home Assistant, let it wake once. Otherwise do step 4 again. Check that the rule has the camera's present address, and that the firewall lets the camera reach Home Assistant on TCP port 6612 |
| The log says that port 6612 could not be opened | Another program on the same machine uses it. Stop it, or do without waking |
| The log says that what Home Assistant passes on comes back to it | The rule is not limited to the camera. Fill in "From" |
| The iCSee app no longer wakes a camera that has no button **Wake up** | The rule sends its connection to Home Assistant too, and [the log](#seeing-who-connects) says so. Turn the option on for it, or take it out of the rule |
| **Wake up** works and the iCSee app does not | Wake the camera once: Home Assistant then learns which server the app uses. Check that Home Assistant may reach the internet on TCP port 6612 |

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| Adding a camera: nothing answered in 5 minutes | The camera did not wake, its address is another one, or Home Assistant cannot reach it | Check the address in your router. Submit again and open the camera's live video in the iCSee app while the dialog waits |
| Adding a camera: it refused the user and password | The login was sent once and is not sent again for 30 minutes | Type the camera's own password, not your iCSee account's |
| **Awake** never turns on | The camera has another address than the one it was set up with, or its port is not reachable | Compare the **IP** sensor with your router, then Reconfigure |
| **Awake** has the attribute `problem: login_refused` | The camera's password was changed | Home Assistant asks for the new one under **Settings > Devices & services** |
| **Awake** has `problem: other_camera` | Another camera has the address now. It was left alone | Reserve the address in your router, or Reconfigure with the right one |
| **Battery** is unknown or does not change | It is read at a wake-up, and a new number is shown once a second wake-up confirms it. A change by one takes three. A reading of exactly 15 % is not believed: that is what the camera says when it does not know | Wait for the next wake-ups |
| **Motion** turns on and nobody was there | The camera reported a motion all the same, for example of an animal | In the iCSee app, turn on human detection or lower the sensitivity of the motion sensor, if your camera has these settings |
| **Awake** turns on and **Motion** does not | The camera woke and reported no motion: nobody was there, or they were gone before it looked | See [Motion or Awake?](#motion-or-awake). Compare with the notifications in the iCSee app. If the app has one that **Motion** does not, please [tell us](https://github.com/hardwaytech/icsee-local/issues/new/choose) |
| **Low** and **High** show a still picture | The camera is asleep | See [Looking at the video](#looking-at-the-video) |
| The video of a camera that is awake does not start | The browser cannot play H.265, or the player was open before the camera woke | Close the player and open it again; try another browser |
| **Motion** turns on without a new **Motion picture**, or many seconds after the camera woke | The camera's Wi-Fi is weak, and the picture takes too long to arrive | Look at the camera's signal in your router. Move the access point or the camera's antenna, or add an access point closer to it |
| **Motion picture** is unknown after a restart | The picture is kept in memory | It is back at the next motion |

## Limitations

- **It wakes a sleeping camera only with the help of your router.** See
  [Waking a camera from Home Assistant](#waking-a-camera-from-home-assistant).
- **One model was tried**, and most of the integration has only run
  against a simulated camera. See [DEVICES.md](DEVICES.md).
- **It reads and never writes.** No setting of a camera is changed.
  There is no pan and tilt, no light or siren, no two-way audio and no
  playback of recordings.
- **The camera's port is tried twice a second**, all day. Without the
  help of your router that is the only way to notice a wake-up, and a
  sleeping camera does not notice it. A camera that can be [woken from
  Home Assistant](#waking-a-camera-from-home-assistant) says itself when
  it wakes.
- **The video is for Home Assistant's own players.** It is served on
  the machine Home Assistant runs on and nowhere else, so a go2rtc or
  a recorder on another machine cannot open it.
- **The traffic is not encrypted.** The pictures and the video cross
  your network in the clear. See
  [HOW_IT_WORKS.md](HOW_IT_WORKS.md#security-model).
- **The dialogs are in English only.**

## Contributing

Reports of how other models behave are the most useful contribution.
Take the camera's serial number and password out of anything you
paste.

For code, see [AGENTS.md](AGENTS.md). The protocol tests run with
Python alone, the others inside Home Assistant with
[uv](https://docs.astral.sh/uv/). No test reaches a real camera:

```sh
python3 -m unittest discover -s tests/protocol -t .
uv run pytest
```

## Acknowledgements

See [ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md).
