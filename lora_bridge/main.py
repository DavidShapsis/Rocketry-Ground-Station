# LoRa to USB bridge for the Rocket Ground Station.
#
# Hardware: a Raspberry Pi Pico (or Pico W / Pico 2) wired to an RFM95W
# (SX1276, 915 MHz) with an antenna. Copy this file as main.py and ulora.py
# (https://github.com/martynwheeler/u-lora) onto the Pico.
#
# The radio settings match Model Rocket V3 Code/Pico/main.py exactly:
#   915.0 MHz, ModemConfig.Bw125Cr45Sf128, rocket address 1 -> this bridge
#   at address 2, no acks.
#
# The pins below match the V3 flight computer's LoRa wiring (SPI0 on
# GP16/18/19, CS GP11, RESET GP12, DIO0 GP13), so a spare V3 board works as
# the bridge with no changes. For a breadboard, wire it the same way or edit
# the pin numbers.
#
# Output to the laptop, one line each:
#   RX {"from":1,"to":2,"id":0,"flags":0,"rssi":-71.2,"snr":9.5,"len":38,"data":"..."}
#   INFO <text>      heartbeat and status
#   ERR <text>       problems
# Input from the laptop (optional uplink, for future rockets):
#   TX <address> <text>
#   PING

import sys
import time
import json
import select
import binascii
from machine import Pin

import ulora
from ulora import LoRa, ModemConfig

# ---------------- settings ----------------
LORA_FREQ_MHZ = 915.0
LORA_TX_POWER_DBM = 20               # only used for uplink
BRIDGE_ADDRESS = 2                    # V3 sends to LORA_GROUND_ADDRESS = 2
SPI_BUS = (0, 18, 19, 16)             # (SPI id, SCK, MOSI, MISO), same as V3 flight computer
LORA_CS_PIN = 11
LORA_RESET_PIN = 12
LORA_DIO0_PIN = 13
OTHER_SPI_CS_PINS = (14, 15, 17)      # V3 board flash x2 and SD: held high so they stay off the bus
HEARTBEAT_MS = 5000

# ---------------- setup ----------------
for _p in OTHER_SPI_CS_PINS + (LORA_CS_PIN,):
    Pin(_p, Pin.OUT, value=1)

try:
    led = Pin("LED", Pin.OUT)
except Exception:
    led = None


def blink():
    if led is not None:
        led.toggle()


rx_queue = []
rx_count = 0
rx_dropped = 0


def on_recv(payload):
    # Called from the radio interrupt: keep it short, print in the main loop.
    global rx_dropped
    if len(rx_queue) < 32:
        rx_queue.append(payload)
    else:
        rx_dropped += 1


try:
    lora = LoRa(SPI_BUS, LORA_DIO0_PIN, BRIDGE_ADDRESS, LORA_CS_PIN,
                reset_pin=LORA_RESET_PIN, freq=LORA_FREQ_MHZ,
                tx_power=LORA_TX_POWER_DBM,
                modem_config=ModemConfig.Bw125Cr45Sf128,
                receive_all=True, acks=False)
except Exception as e:
    # Most likely wiring: ulora checks the radio answers in LoRa mode.
    while True:
        print("ERR radio init failed: {} (check wiring, 3.3V power, pins)".format(e))
        time.sleep(2)

lora.on_recv = on_recv
lora.set_mode_rx()
print("INFO bridge ready, {} MHz, address {}".format(LORA_FREQ_MHZ, BRIDGE_ADDRESS))

poller = select.poll()
poller.register(sys.stdin, select.POLLIN)


def send_uplink(addr, text):
    lora.send(text, addr)
    t0 = time.ticks_ms()
    while lora._mode == ulora.MODE_TX and time.ticks_diff(time.ticks_ms(), t0) < 1000:
        time.sleep_ms(2)
    ok = lora._mode != ulora.MODE_TX
    lora.set_mode_rx()
    return ok


def handle_command(line):
    line = line.strip()
    if not line:
        return
    if line == "PING":
        print("INFO pong")
        return
    if line.startswith("TX "):
        parts = line.split(" ", 2)
        if len(parts) < 3:
            print("ERR usage: TX <address> <text>")
            return
        try:
            addr = int(parts[1])
        except ValueError:
            print("ERR bad address")
            return
        if send_uplink(addr, parts[2]):
            print("INFO sent {} bytes to {}".format(len(parts[2]), addr))
        else:
            print("ERR send timed out")
        return
    print("ERR unknown command")


last_hb = time.ticks_ms()
while True:
    while rx_queue:
        p = rx_queue.pop(0)
        rx_count += 1
        msg = p.message
        out = {"from": p.header_from, "to": p.header_to, "id": p.header_id,
               "flags": p.header_flags, "rssi": p.rssi, "snr": p.snr, "len": len(msg)}
        try:
            out["data"] = msg.decode()
        except Exception:
            out["hex"] = binascii.hexlify(msg).decode()
        print("RX " + json.dumps(out))
        blink()

    for _ in range(4):                 # handle a few queued command lines per pass
        if not poller.poll(0):
            break
        try:
            handle_command(sys.stdin.readline())
        except Exception as e:
            print("ERR {}".format(e))

    if time.ticks_diff(time.ticks_ms(), last_hb) >= HEARTBEAT_MS:
        last_hb = time.ticks_ms()
        print("INFO alive, {} packets received{}".format(
            rx_count, ", {} dropped".format(rx_dropped) if rx_dropped else ""))

    time.sleep_ms(5)
