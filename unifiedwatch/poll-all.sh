#!/bin/sh
# Unified vehicle watch — LaunchAgent entry point (all registered vehicles).
# Runs under the venv314 interpreter on purpose: its identity holds the
# Host Bluetooth grant the direct lane's subprocess needs (an SSH-launched
# or system-python parent gets Bluetooth denied by TCC).
exec /Users/user/scentctl/.venv314/bin/python /Users/user/vehiclewatch/unifiedwatch/poll_all.py
