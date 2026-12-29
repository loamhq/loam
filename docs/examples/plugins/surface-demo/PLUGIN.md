---
id: surface-demo
name: Surface Demo
version: 1.0.0
author: Loam
api: 0
kind: [extension]
description: A small example of a plugin that holds its own conversations with your agents, separate from the ones in Loam's app.
server:
  run: python3 server/main.py
  always_on: true
touches:
  network: []
  record: none
  memory: none
  server: true
contributes:
  thread.surface:
    label: Surface Demo
    why: Holds demo conversations of its own through Loam's scoped surface gateway.
---

# Surface Demo

A minimal reference surface plugin with no external service and no
dependencies beyond Python's standard library. It demonstrates how any
plugin can hold conversations with Loam's agents using only its scoped
surface URL (`LOAM_PLUGIN_SURFACE_URL`) and its per-plugin surface token
(`LOAM_PLUGIN_SURFACE_TOKEN_FILE`), without ever reading a server-wide
broker token.

## What you can do

- Start a conversation with one or more agents in your Loam.
- Send messages as the owner or as a named non-owner, including voice
  attachments.
- Follow live replies, failure reasons, and agent-initiated posts over
  server-sent events or polling.

## How to use it

1. Turn on **Surface Demo** in Settings › Plugins.
2. Check its status at `/x/surface-demo/` or run `python3 server/main.py --roundtrip`
   with `LOAM_PLUGIN_SURFACE_URL` and `LOAM_PLUGIN_SURFACE_TOKEN_FILE` set.
3. Turn it off at any time: its surface token is revoked immediately while
   its conversation records stay in your vault.

Nothing leaves your server. This example talks only to Loam's local plugin
gateway on loopback.

---

## Technical details

- Declares `contributes.thread.surface` with `label` and `why`, shown before
  install and turning on as **"Can speak to your agents as you"**.
- Authenticates every call with `X-Loam-Surface-Token` read from
  `$LOAM_PLUGIN_SURFACE_TOKEN_FILE`.
- Uses `server.always_on: true` so a background SSE listener stays connected
  to `$LOAM_PLUGIN_SURFACE_URL/events` for agent-initiated posts.
- Always sends an explicit `sender` object on every message:
  `{"role": "owner"}` for the verified owner, or
  `{"role": "other", "name": "..."}` for anyone else.
