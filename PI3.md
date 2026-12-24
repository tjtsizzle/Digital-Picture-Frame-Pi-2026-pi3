# picframe3 for the Raspberry Pi 3 (1080p)

A port of [picframe3](https://github.com/sapnho/Digital-Picture-Frame-Pi-2026)
3.39.0 (MIT licence, see LICENSE) to boards with OpenGL ES 2 graphics.
Not made or supported by the picframe3 authors: please don't report problems
with this version to them.

## Install

The quick way, on Raspberry Pi OS Lite (64-bit):

    curl -fsSL https://raw.githubusercontent.com/tjtsizzle/Digital-Picture-Frame-Pi-2026-pi3/pi3/packaging/install.sh | bash

Or from a downloaded copy:

Use a spare SD card, so the old frame is still there if you want it back.

1. In Raspberry Pi Imager choose Raspberry Pi OS Lite (64-bit). Set the
   hostname, user, Wi-Fi, and turn on SSH.
2. From the PC, in the folder holding the download:
   `scp picframe3-pi3.tar.gz pi@frame.local:`
3. `ssh pi@frame.local`, then:

       tar xzf picframe3-pi3.tar.gz
       cd picframe3-pi3
       bash packaging/install.sh

   Say yes to the network share when setup asks how pictures get onto the frame.
4. `sudo reboot`, then `cd ~/picframe3-pi3` and, before relying on it:

       sudo systemctl stop picframe3@$USER
       picframe3 bench
       sudo systemctl start picframe3@$USER

5. Settings and gallery: http://frame.local:9000/

## What is different from the original

- Draws with OpenGL ES 2 when ES 3 is missing. Still works on a Pi 4 or 5.
- Video colour conversion runs on the GPU.
- Clips the Pi 3 cannot decode (HEVC, 4K, 60 fps at 1080p, 10-bit) are converted
  once in the background to 1080p30 H.264 in `~/.cache/picframe3/video` (4 GB at
  most). Until then they show as a still picture. Originals are not changed.
- `picframe3 bench` times every transition on the real screen.
- The built-in updater is off: it would install the original, which does not
  start on a Pi 3.

- `power.tv_cec` switches a television off and on with the screen, over HDMI (CEC).
  Try it by hand with `picframe3 tv off` and `picframe3 tv on`.

- `viewer.border_style` puts artwork around each picture and video (with `fit: blur`).
  Your own styles: a folder in `~/Pictures/.borders` with any of `corner.png`,
  `edge.png` and `topper.png`. `picframe3 borders --copy christmas NAME` makes one
  to start from.

## Limits

- 1080p screens (2048 pixels is the graphics chip's maximum).
- HDR clips are converted without tone mapping and may look a little flat.
- With Ken Burns set to "pan", upright photos are scaled down to fit 2048 pixels
  and look slightly softer.
