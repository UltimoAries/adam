# Local buffered replies

ADAM can start Piper before a spoken Ollama answer finishes. Both LAN Ollama (including the Galaxy host) and local Ollama use the same chat API. No model changes, cloud accounts, or extra services are required. The health endpoint reports `reply_stream: 1` when this head-end supports the protocol.

## Compatibility

- **Existing speakers** receive their usual complete page. For conversation, Piper can work on the first sentence while Ollama finishes the answer. Cached local speech is available immediately after the first successful synthesis of the same text.
- **v35 speakers** add `buffered=1` to the authenticated poll. They can start playback during download and receive subsequent sentences on the same page. When the server lacks this capability, they use the original full-page protocol. Recorded voice pages and the intercom keep their existing transports.
- **The iPad kiosk** requests early audio for conversational replies using local Piper. Its signed-in browser can play a complete sentence while Ollama finishes the answer. Timers, weather and device commands keep their whole-reply playback. See [kiosk voice](KIOSK_VOICE.md).
- **Text-only requests** retain their existing reply policy. Structured previews, tool calls and thinking text never feed the sentence queue. Device actions run through the original handlers and are never repeated to recover lost audio.

## Flow and bounds

The configured model deadline applies until the first audio is published. When a buffered reply is already available and the original deadline expires, ADAM can wait once for the rest of that answer. The extra wait is at most one configured timeout and ends within six seconds of starting the first sentence synthesis. This leaves time for Piper before the speaker's eight-second stall limit. Text responses and older speakers retain their original timeouts.

For spoken conversation, a bounded Ollama NDJSON reader validates each message and starts the first stable sentence on a separate thread. A complete answer is still required to finish the page. A failure before publication may use the existing Pi fallback. A failed published stream is closed without replaying a new answer. A listener may already have heard its first sentence.

On a supporting speaker the first available PCM is an ordinary page offer with `buffered: true`. The offer byte count describes currently available audio. Read `GET /api/units/{unit_id}/pages/{page_id}/parts/{offset}` with the paired speaker's normal authorization. Offset counts decoded PCM bytes and must be even. Each response starts with one byte (0 for more or 1 for final) and contains zero or more new mono signed little-endian 16-bit samples at 16 kHz. Retry at the same offset after an empty non-final response. An empty final part ends the page. The full-page endpoint never returns an incomplete reply.

Audio is appended in PSRAM up to 480,000 bytes per reply. The player waits for 160 ms of audio or a complete short reply, then acknowledges playback once. The DAC applies its usual warmup and never advances the cursor beyond published samples. Missing samples cause bounded silence instead of dropped words. A single delivered acknowledgement after the final audio enables follow-up listening. Cancellation and interruption terminate the same page. Incomplete pages are invalidated on server restart.

The RAM-only local speech cache is limited to 64 entries and 4 MiB of PCM. Keys include exact trimmed text and the voice manifest (including model and configuration hashes). File integrity is checked on reuse. Previews always run Piper. Clearing the server process drops the cache. Live status, weather and device actions still run on each request.

## Verification

Run `python -m unittest headend.test_reply_stream -v` and `python -m tools.check_buffered_speech path/to/voice.zip` in the head-end environment. The latter uses a disposable voice library and does not contact a live speaker. It reports warm generation and cache timings for that computer. The fleet's existing session timings also record `first_sentence`, `first_audio` and `first_page_ready` during streamed conversation. These are server timings, not microphone-to-speaker measurements.

Deploy the head-end first, then flash only the matching firmware for each board. Check a short answer, a two-sentence answer, an interruption and a follow-up. For rollback, prior firmware plays complete pages on the new server. The new firmware also accepts complete pages from a prior server.
