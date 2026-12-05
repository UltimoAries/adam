# Phone conversation host

A phone running Ollama in Termux can serve conversation while the Pi handles
speech recognition and Piper speech output. On **Model services**, enter its
private LAN address under **Model host address**, check the host, and select
**Model host for conversation; Pi for speech recognition**. Choose the installed
conversation model and save. Do not select hosting for both services unless
the phone also serves a compatible recognition service.

Ollama's catalog and loaded-model APIs provide the capability response to the
head-end. No extra registration server, callback, or credentials exchange is
needed. A successful metadata check does not measure inference speed; use
**Try a conversation** to test the saved route without speaking or controlling
devices. Keep the phone and Pi on a trusted LAN and reserve the phone's address.

## Diagnosing a stopped or slow host

Check these independently:

1. Does the Pi reach the phone's LAN address and Ollama port? A healthy server
   on the phone itself does not prove LAN reachability. Reconnecting Wi-Fi can
   clear a stale connection; confirm that the reserved address has not changed.
2. Is `adam-ollama` running and the selected model loaded? In Termux, inspect
   `sv status adam-ollama`, `~/adam-phone/server.env`, and
   `$PREFIX/var/log/adam-ollama/current`.
3. Is exactly one model runner active? An orphan `llama-server` can retain a
   second model copy after the Ollama server exits, increasing memory pressure.
4. Does the model's thread count fit Android's background CPU allocation?
   Check `Cpus_allowed_list` in `/proc/<runner-pid>/status`, then benchmark with
   the screen off. A wake lock does not guarantee access to all CPU cores.
5. Is ADAM keeping recognition local on a conversation-only host? Sending STT
   to a missing service can activate the shared fallback before conversation.

On a Galaxy S23 Ultra checked on 2026-11-14, Android allowed CPUs `0-2` in the
background. The existing four-thread `adam-phone:latest` configuration stalled
badly. Three threads produced warm short answers in about 3.1–5.4 seconds,
within the existing six-second deadline; two threads were slower. This is a
measured configuration for that device, not a universal phone default.
The model alias uses `qwen3:1.7b`, `num_ctx=4096`, and now `num_thread=3`.

To change a model's thread count, save its current `ollama show --modelfile`
output, edit only `PARAMETER num_thread`, and recreate the alias from that file.
This reuses installed model weights. Warm the model and verify the live ADAM
conversation route afterward. Avoid increasing timeouts until the actual
latency and CPU/memory constraints have been measured.

## Existing Termux service repair

`repair-service.sh` is for an existing **single Ollama server** managed by
Termux `termux-services` as `adam-ollama`. It requires the existing
`~/adam-phone/server.env` and `warm-model.sh`. It does not install Ollama, download
weights, change the bind address, or change model parameters.

Copy the script to Termux and run:

```sh
bash repair-service.sh
```

It backs up the current run/finish scripts under
`~/adam-phone/service-backup-<timestamp>`, stops the service, cleans up its stale
Ollama runners, and installs a runit `finish` hook. Subsequent exits clean up
model runners and the warmup process group before the service restarts. A
two-second startup delay bounds restart churn while Wi-Fi reconnects.
The existing wake-lock, boot configuration, log rotation, and models are kept.

To roll back, stop `adam-ollama`, restore the saved `run` and (if present)
`finish` scripts, remove the newly added `finish` if the backup had none, and
start the service again. Restore the saved Modelfile separately if reverting
model parameters.

Termux:Boot may require the first unlock after Android restarts. Its official
[startup instructions](https://github.com/termux/termux-boot) cover boot scripts
and wake locks. Continue testing screen-off operation after Android updates.
