"""Overlap complete, speakable sentences with text generation and one device page."""
import re
import threading
import time

from .latency import mark

# Require whitespace AND a following visible token. A trailing period might
# still be part of a decimal, ellipsis or abbreviation on the next token.
_BOUNDARY = re.compile(r'''[.!?]+["'”’)]*\s+(?=\S)''')
_ABBR = re.compile(r'(?:\b(?:mr|mrs|dr|ms|prof|st|sr|jr|vs|etc|e\.g|i\.e)|\b[A-Za-z])\.$', re.I)


def pieces(text):
    start = 0
    for match in _BOUNDARY.finditer(text):
        phrase = text[start:match.end()].strip()
        if _ABBR.search(phrase) or not any(c.isalnum() for c in phrase):
            continue
        yield phrase
        start = match.end()
    if text[start:].strip():
        yield text[start:].strip()


class SentenceStream:
    """A bounded per-answer producer. Only the first complete sentence is speculative.

    While the model is still writing, run Piper on a separate thread. Older units
    get a single complete page. Once any audio has been offered, never retry the
    turn with another provider or replay it after a failure.
    """
    def __init__(self, entry, synthesize, normalize, valid):
        self.entry = entry
        self.synthesize, self.normalize, self.valid = synthesize, normalize, valid
        self.lock = threading.Lock()
        self.prefix = self.future = None
        self.stopped = False
        self.audio = []
        self.started = None

    def feed(self, text, pool):
        if self.prefix or self.stopped or len(text) > 200:
            return
        parts = list(pieces(text))
        if len(parts) < 2 or len(parts[0]) > 190:
            return
        self.prefix = parts[0]
        mark(self.entry, 'first_sentence')
        self.started = time.monotonic()
        self.future = pool.submit(self._speak, self.prefix, self.prefix, False)

    def _check(self):
        if self.stopped or not self.valid():
            raise ValueError('Speech cancelled')

    def _speak(self, sentence, text, final):
        self._check()
        pcm = self.normalize(self.synthesize(sentence))
        with self.lock:
            self._check()
            if not self.audio:
                mark(self.entry, 'first_audio')
            if sum(map(len,self.audio)) + len(pcm) > 480000:
                raise ValueError('Reply exceeds 15 seconds')
            self.audio.append(pcm)
            self.publish(pcm, text, final)

    def finish(self, result):
        try:
            self._check()
            text = result['text']
            if not 1 <= len(text) <= 200:
                raise ValueError('Invalid reply length')
            parts = list(pieces(text))
            if self.future:
                self.future.result()
                if not parts or parts.pop(0) != self.prefix:
                    raise ValueError('Model changed a spoken prefix')
            else:
                self.started = time.monotonic()
            if not parts:
                if not self.audio:
                    raise ValueError('No speech')
                with self.lock:
                    self._check()
                    self.publish(b'', text, True)
            # Keep pathological punctuation from turning into a long series of
            # model calls. The worker handles any remaining sentences together.
            if len(parts) > 4:
                parts = parts[:3] + [' '.join(parts[3:])]
            for i, part in enumerate(parts):
                self._speak(part, text, i == len(parts)-1)
            return dict(result, synthesis_ms=round((time.monotonic()-self.started)*1000))
        except Exception:
            self.abort()
            raise

    def abort(self):
        with self.lock:
            self.stopped = True
            if self.future:
                self.future.cancel()
            return self.published


class ReplyStream(SentenceStream):
    def __init__(self, state, unit, entry, synthesize, normalize, valid):
        super().__init__(entry, synthesize, normalize, valid)
        self.state, self.unit = state, unit
        self.buffered = state.can_buffer(unit)
        self.page_id = None

    @property
    def published(self):
        return self.page_id is not None

    def publish(self, pcm, text, final):
        if self.page_id:
            self.state.extend_reply(self.unit, self.page_id, pcm, text, final)
        elif self.buffered or final:
            # Link the page before the poller can offer it.
            with self.state.lock:
                page = self.state.enqueue([self.unit], b''.join(self.audio),
                                          'text' if final else 'stream', text)[0]
                self.page_id = page['id']
                self.entry.setdefault('reply', {})['page_id'] = self.page_id
            mark(self.entry, 'first_page_ready')

    def finish(self, result):
        reply = super().finish(result)
        return dict(reply, status='queued', answer_status=result['status'], page_id=self.page_id)

    def abort(self):
        if super().abort():
            self.state.abort_reply(self.unit, self.page_id)
            return True
        return False
