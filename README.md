Please report any [issues](https://github.com/hardwaytech/icsee-local/issues) and feel free to raise [pull requests](https://github.com/hardwaytech/icsee-local/pulls).

# ICSee Local

This is a Home Assistant integration for the solar and battery cameras
of the iCSee app that works over your own network, without going via
the cloud.

These cameras sleep almost all the time and answer nothing while they
do. When something moves in front of one, it wakes for a few seconds.
ICSee Local notices that within about a second, takes a picture and
reads the battery, and lets it sleep again.

For each camera you add, you get:

- **Motion**: on when something moved, which is what wakes the camera.
- **Awake**: on while the camera is awake.
- **Picture**: the last picture the camera took. One is taken at every
  wake-up, before anything else is asked.
- **Low and High**: its two live video streams, while it is awake.
- **Keep awake**: a switch that keeps the camera awake once it woke,
  so that there is time to look at the video.
- **Battery and Charging**, and when it last moved and woke.

**What it cannot do is wake a sleeping camera.** The iCSee app can,
through the maker's cloud. On the local network, the cameras that were
tried ignore the app's own wake-up request (see [HOW_IT_WORKS.md](HOW_IT_WORKS.md#waking-a-camera)).
What works today is in [Looking at the video](#looking-at-the-video).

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

One entry and one device per camera, with eleven entities. For a
device named "Camera Porch":

| Entity | Example id | What it is |
|---|---|---|
| **Low** | `camera.camera_porch_low` | The smaller video stream |
| **High** | `camera.camera_porch_high` | The full-size video stream |
| **Picture** | `image.camera_porch_picture` | The last picture the camera took |
| **Motion** | `binary_sensor.camera_porch_motion` | On when the camera wakes or reports a motion, and for a minute after |
| **Awake** | `binary_sensor.camera_porch_awake` | On while the camera is awake |
| **Charging** | `binary_sensor.camera_porch_charging` | On while the sun charges the battery |
| **Battery** | `sensor.camera_porch_battery` | In percent. A new number is shown once a second wake-up confirms it |
| **Last motion** | `sensor.camera_porch_last_motion` | When something last moved |
| **Last wake-up** | `sensor.camera_porch_last_wake_up` | When it last woke |
| **IP** | `sensor.camera_porch_ip` | The address it was set up with |
| **Keep awake** | `switch.camera_porch_keep_awake` | Keeps the camera awake once it woke |

The model, the firmware and the serial number are under "Device info"
on the device's page.

Each one in detail, with example automations, is in
[ENTITIES.md](ENTITIES.md).

### Motion or Awake?

Use **Motion** in your automations. It turns on when the camera wakes,
because the camera's own motion sensor is what wakes it, and stays on
for a minute after the last motion. **Awake** only says whether the
camera can be reached now.

**Opening the camera in the iCSee app turns Motion on too.** That also
wakes it, and the camera does not say which of the two it was. It can
send a report of a motion, but on the camera that was watched for two
weeks only about one wake-up in five came with one.

## Looking at the video

There is video only while the camera is awake, which by itself lasts
seconds. To have time to look:

1. Turn on **Keep awake**. Nothing happens while the camera sleeps.
2. The next time it wakes, by itself, by someone walking past or
   because the iCSee app opened it, Home Assistant keeps it awake.
3. Open **Low** or **High**.

Looking at the video keeps the camera awake too. While it sleeps, both
show the last picture.

**This uses the battery up**, so the camera is let go after 5 minutes,
and **Keep awake** turns itself off then. For the same reason, do not
leave a live view open on a wall tablet: it would keep the camera awake
for 5 minutes at each wake-up.

Both streams are H.265. A browser that cannot play H.265 shows no
video for them.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| Adding a camera: nothing answered in 5 minutes | The camera did not wake, its address is another one, or Home Assistant cannot reach it | Check the address in your router. Submit again and open the camera's live video in the iCSee app while the dialog waits |
| Adding a camera: it refused the user and password | The login was sent once and is not sent again for 30 minutes | Type the camera's own password, not your iCSee account's |
| **Awake** never turns on | The camera has another address than the one it was set up with, or its port is not reachable | Compare the **IP** sensor with your router, then Reconfigure |
| **Awake** has the attribute `problem: login_refused` | The camera's password was changed | Home Assistant asks for the new one under **Settings > Devices & services** |
| **Awake** has `problem: other_camera` | Another camera has the address now. It was left alone | Reserve the address in your router, or Reconfigure with the right one |
| **Battery** is unknown or does not change | It is read at a wake-up, and a new number is shown once a second wake-up confirms it. A change by one takes three. A reading of exactly 15 % is not believed: that is what the camera says when it does not know | Wait for the next wake-ups |
| **Motion** turns on and nobody was there | The iCSee app opened the camera, or its motion sensor saw something warm, such as an animal | Lower the sensitivity of the motion sensor in the iCSee app, if your camera has that setting |
| **Low** and **High** show a still picture | The camera is asleep | See [Looking at the video](#looking-at-the-video) |
| The video of a camera that is awake does not start | The browser cannot play H.265, or the player was open before the camera woke | Close the player and open it again; try another browser |
| **Picture** is unknown after a restart | The picture is kept in memory | It is back at the next wake-up |

## Limitations

- **It cannot wake a sleeping camera.**
- **One model was tried**, and most of the integration has only run
  against a simulated camera. See [DEVICES.md](DEVICES.md).
- **It reads and never writes.** No setting of a camera is changed.
  There is no pan and tilt, no light or siren, no two-way audio and no
  playback of recordings.
- **The camera's port is tried twice a second**, all day. That is
  the only way to notice a wake-up, and a sleeping camera does not
  notice it.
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
