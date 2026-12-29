# Entities

Everything ICSee Local puts on a camera's device, and how to use it in
an automation.

- [The camera's device](#the-cameras-device)
- [Entities](#entities)
- [What happens at a wake-up](#what-happens-at-a-wake-up)
- [Examples](#examples)

## The camera's device

Each camera is one entry under **Settings > Devices & services > ICSee
Local**, and the entry has one device.

- **The entry and the device share one name.** Rename either and the
  other follows. The entity ids do not change with a rename.
- **Device info** shows the model, the firmware and the serial number
  the camera reported. No sensor repeats them; in a template they are
  `device_attr('<any entity of the camera>', 'model')`, and
  `sw_version` and `serial_number` the same way. The camera also
  reports a MAC address, which is not shown: on the camera that was
  tried it is not the one it has on the network.
- **The entities are always available**, but for [Wake up](#wake-up). A
  camera that sleeps is a camera that works.

## Entities

### Motion

A `binary_sensor` with device class `motion`.

- **On** when the camera reports a motion, 1 to 3 seconds after it
  woke. That is the same report the iCSee app makes a notification of.
- **Not at every wake-up.** The camera's motion sensor wakes it for
  anything warm that moves, such as a cloth in the sun. It then looks
  again, and reports only some of the wake-ups. **Awake** and **Last
  wake-up** show all of them.
- **What the camera does not report is missed.** Someone who walks past
  quickly can wake it without a report. The app does not tell of it
  either.
- **Off** one minute after the last motion. The camera never says that
  a motion ended.
- It does not turn on while the camera is not logged in to: see
  `problem` under [Awake](#awake).

### Awake

A `binary_sensor`, diagnostic: on from the moment the camera answers
until it has not answered for 5 seconds. A camera that can be
[woken](#wake-up) says itself when it falls asleep, and this turns off
at once.

| Attribute | |
|---|---|
| `problem` | Empty when all is well. `login_refused`: the camera does not take the login of its entry. `other_camera`: another camera has its address. In both cases nothing is sent to the camera until its entry is changed |

### Motion picture

An `image`: the picture of the last motion. Its state is the time it was
taken.

- One is taken as soon as the camera wakes. If the camera then reports
  a motion, that one is shown here, and another is taken and takes its
  place.
- **It goes with [Motion](#motion).** A wake-up without a report does
  not change it, and neither does looking at the video. **Low** and
  **High** show the picture of those.
- **Over a weak Wi-Fi link it can take seconds to arrive.** **Motion**
  can then turn on first, and the picture follows. It is waited for
  until 8 seconds after the camera woke.
- It is kept in memory, one per camera, and unknown after a restart
  until the next motion. `image.snapshot` saves it to a file.
- Until version 0.2.0 it was called **Picture**, and changed at every
  wake-up. A camera that was added before keeps the id of its entity,
  `image.camera_porch_picture`.

### Low and High

The camera's two video streams, as `camera` entities.

- **While the camera is awake** they play, with sound.
- **While it sleeps** they show the last picture the camera took, at a
  motion or not, and have no stream. If the camera can be
  [woken](#wake-up), they have one: opening it wakes the camera, which
  takes 4 to 5 seconds, and the video starts some seconds after that. A
  still picture (`camera.snapshot`) does not wake it.
- **Whoever already looks when the camera wakes** gets its pictures as
  they come. For the video itself, close the player and open it again.

### Keep awake

A `switch`. While it is on, the camera is kept awake from its next
wake-up on, or from now if it is awake.

- It does not wake the camera: turn it on, then press
  [Wake up](#wake-up).
- It turns itself off after the camera was kept awake for 5 minutes.
  The camera is then left alone until it has slept.
- It is off after a restart of Home Assistant.

### Wake up

A `button`: wakes the camera. It is there only if you turn on **Wake the
camera from Home Assistant** in the camera's options, and needs a rule
in your router: see the
[README](README.md#waking-a-camera-from-home-assistant).

- **Unavailable** while the camera is not connected to Home Assistant.
  After a restart that can last until the camera next wakes by itself.
- The camera answers 4 to 5 seconds after the press, takes a picture
  that **Low** and **High** show, reports its battery and goes back to
  sleep, unless **Keep awake** is on or someone looks at the video.
- If the camera does not wake within 9 seconds, the press fails, and an
  automation that pressed the button stops there.
- It does not turn **Motion** on, and does not change **Motion
  picture**, unless the camera reports a motion while it is awake.

### Battery and Charging

A `sensor` in percent, and a `binary_sensor`. The camera reports both at
each wake-up, and they keep their value over a restart.

**Charging** is what the camera last reported. **Battery** waits until
the readings are steady, because the camera that was tried is now and
then far off at a single wake-up:

- A new number is shown once a second wake-up agrees with it, to within
  3 %. So the battery of a new camera is unknown until its second
  wake-up.
- A single reading that is far off is never shown.
- A battery that runs down or charges fast is followed one wake-up
  behind, although no two readings agree.
- A change by 1 % is shown when three wake-ups in a row say it, so the
  number does not go back and forth.

A camera can say that it does not know its battery. Such a report is
ignored: the percentage in it is not a real one. The camera that was
tried then says 15 %, now and then without saying that it does not
know. So 15 % is never shown: at that charge, the value before stays
until the camera says another one.

### Last motion, Last wake-up and IP

Two times and an address. The times are kept over a restart. The
address is the one the camera was set up with.

## What happens at a wake-up

| Seconds after the camera woke | |
|---|---|
| 0 to 0.5 | Home Assistant notices: **Awake** and **Last wake-up** |
| 0.2 to 0.5 later | One login, and the camera takes a picture |
| 0.2 to 0.4 later | The serial number is checked. **Low** and **High** show the picture |
| right after | **Battery** and **Charging** |
| 1 to 3, or later | If the camera reports a motion: **Motion picture**, then **Motion** and **Last motion**, and right after a second **Motion picture** |
| 2 after the report, or 8 without one | Home Assistant hangs up, unless **Keep awake** is on or someone looks at the video |

An automation that starts with **Motion** has 2 seconds to turn **Keep
awake** on. A camera that nobody holds awake falls asleep about 14
seconds after it woke, so the wait for a report does not keep it awake
for longer. One that was held for longer than that sleeps soon after the
last connection is closed: in the two cases that were measured, at once
and after 1.6 seconds.

These are the times over a good Wi-Fi link. Over a weak one the picture
takes longer, and everything after it waits. If the camera stops
answering in the middle of it, a motion it had reported by then is told
all the same, without a new picture.

The seconds are counted from when the camera first answers. Before that
it has to start up, and how long that takes after something moved was
not measured.

## Examples

### Send the picture of a motion

The picture of the motion is normally there when **Motion** turns on,
so the automation uses it at once. If the camera's Wi-Fi is weak, have
the automation wait a few seconds for **Motion picture** to change.

```yaml
alias: Send a picture when something moves on the porch
triggers:
  - trigger: state
    entity_id: binary_sensor.camera_porch_motion
    from: "off"
    to: "on"
actions:
  - action: image.snapshot
    target:
      entity_id: image.camera_porch_motion_picture
    data:
      filename: /media/porch.jpg
  - action: notify.send_message
    target:
      entity_id: notify.my_phone
    data:
      message: Something moved on the porch
mode: single
```

### Keep the camera awake when something moves at night

```yaml
alias: Keep the porch camera awake at night
triggers:
  - trigger: state
    entity_id: binary_sensor.camera_porch_motion
    from: "off"
    to: "on"
conditions:
  - condition: sun
    after: sunset
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.camera_porch_keep_awake
mode: single
```

### Take a picture every morning

For a camera that can be [woken](#wake-up). The picture is that of
**Low**, since **Motion picture** does not change here.

```yaml
alias: Take a picture of the porch every morning
triggers:
  - trigger: time
    at: "08:00:00"
actions:
  - action: button.press
    target:
      entity_id: button.camera_porch_wake_up
  - delay: 3
  - action: camera.snapshot
    target:
      entity_id: camera.camera_porch_low
    data:
      filename: /media/porch-morning.jpg
mode: single
```

### Say when a battery is low

```yaml
alias: Say when the porch camera's battery is low
triggers:
  - trigger: numeric_state
    entity_id: sensor.camera_porch_battery
    below: 20
actions:
  - action: notify.send_message
    target:
      entity_id: notify.my_phone
    data:
      message: >-
        The porch camera has {{ states('sensor.camera_porch_battery') }} %
        left. Clean its solar panel.
mode: single
```
