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
- **The entities are always available.** A camera that sleeps is a
  camera that works.

## Entities

### Motion

A `binary_sensor` with device class `motion`.

- **On** when the camera reports a motion. It does so 1.4 seconds
  after it woke in the middle of the cases, and 2.9 at most.
- **Off** one minute after the last report. The camera never says that
  a motion ended.

### Awake

A `binary_sensor`, diagnostic: on from the moment the camera answers
until it has not answered for 5 seconds.

| Attribute | |
|---|---|
| `problem` | Empty when all is well. `login_refused`: the camera does not take the login of its entry. `other_camera`: another camera has its address. In both cases nothing is sent to the camera until its entry is changed |

### Picture

An `image`: the last picture the camera took for Home Assistant. Its
state is the time it was taken.

| Attribute | |
|---|---|
| `motion` | `true` if it was taken at a motion |

- One is taken at every wake-up, and another when a motion is
  reported.
- It is kept in memory, one per camera, and unknown after a restart
  until the next wake-up. `image.snapshot` saves it to a file.

### Low and High

The camera's two video streams, as `camera` entities.

- **While the camera is awake** they play, with sound.
- **While it sleeps** they show the last picture, and have no stream.
- **Whoever already looks when the camera wakes** gets its pictures as
  they come. For the video itself, close the player and open it again.

### Keep awake

A `switch`. While it is on, the camera is kept awake from its next
wake-up on, or from now if it is awake.

- It does not wake the camera.
- It turns itself off after the camera was kept awake for 5 minutes.
  The camera is then left alone until it has slept.
- It is off after a restart of Home Assistant.

### Battery and Charging

A `sensor` in percent, and a `binary_sensor`. Both are what the camera
reported at its last wake-up, and keep their value over a restart.

A camera can say that it does not know its battery. Such a report is
ignored: the percentage in it is not a real one.

### Last motion, Last wake-up and IP

Two times and an address. The times are kept over a restart. The
address is the one the camera was set up with.

## What happens at a wake-up

| Seconds after the camera woke | |
|---|---|
| 0 to 1 | Home Assistant notices: **Awake** and **Last wake-up** |
| right after | One login, then the first **Picture**, **Battery** and **Charging** |
| about 1.4 | If the camera reports a motion: **Motion**, **Last motion** and a second **Picture** |
| about 3 | Home Assistant hangs up, unless **Keep awake** is on or someone looks at the video |

After a motion the connection is held for 2 more seconds, so that an
automation that starts with **Motion** can still turn **Keep awake**
on. The camera goes back to sleep soon after the last connection is
closed: in the two cases that were measured, at once and after 1.6
seconds.

## Examples

### Send the picture of a motion

The picture of the motion comes a moment after **Motion** turns on, so
the automation waits for it.

```yaml
alias: Send a picture when something moves on the porch
triggers:
  - trigger: state
    entity_id: binary_sensor.camera_porch_motion
    from: "off"
    to: "on"
actions:
  - wait_for_trigger:
      - trigger: state
        entity_id: image.camera_porch_picture
    timeout: 3
  - action: image.snapshot
    target:
      entity_id: image.camera_porch_picture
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
