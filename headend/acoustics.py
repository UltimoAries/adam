"""Administrator-led comparisons. The phone controls playback, one trial at a time."""
import asyncio
from dataclasses import dataclass
import json
import math
import re
import sqlite3
import time
from typing import Literal
import uuid

from fastapi import HTTPException
import numpy as np
from pydantic import BaseModel, Field


class SeriesStep(BaseModel):
    run: str = Field(pattern=r'^[a-f0-9]{32}$')
    step: int = Field(ge=1, le=18)
    repeats: Literal[1, 3, 5]
    position: str = Field(max_length=64)
    left: Literal['V4', 'V5']
    sample: Literal['built-in', 'phone file']

    @property
    def gain_db(self):
        return 0 if self.step <= 3 else (0, -6, -12)[(self.step - 4) % 3]


class StartTrial(BaseModel):
    units: list[str] = Field(min_length=1, max_length=2)
    mode: Literal['wake', 'pickup']
    series: SeriesStep | None = None


class ComparisonLog:
    """Bounded, admin-only results. Never copy speech, clip names or transcripts here."""
    def __init__(self, state):
        self.state = state
        with state.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS acoustic_results (
                trial TEXT PRIMARY KEY, run TEXT NOT NULL, step INTEGER NOT NULL, result TEXT NOT NULL,
                UNIQUE(run, step))''')

    def recent(self):
        with self.state.db() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT result FROM acoustic_results ORDER BY rowid')]

    def save(self, trial):
        step = trial.series
        rows = [dict({k: v for k, v in row.items() if k != 'text'}, mount=mount)
                for row, mount in zip(trial.finished['rows'], ('V4', 'V5'), strict=True)]
        result = dict(**step.model_dump(), id=trial.id, mode=trial.mode, gain_db=step.gain_db,
                      date=trial.created, rows=rows)
        with self.state.db() as db:
            previous = db.execute('SELECT trial FROM acoustic_results WHERE run=? AND step=?',
                                  (step.run, step.step)).fetchone()
            if previous and previous[0] != trial.id:
                raise HTTPException(409, 'This step was already saved. Start a new test.')
            if not previous:
                db.execute('INSERT INTO acoustic_results VALUES (?, ?, ?, ?)',
                           (trial.id, step.run, step.step, json.dumps(result)))
                db.execute('''DELETE FROM acoustic_results WHERE run NOT IN (
                    SELECT run FROM acoustic_results GROUP BY run ORDER BY max(rowid) DESC LIMIT 20)''')
        return result


def _db(power):
    return round(10 * math.log10(power / 32768**2), 1) if power > 0 else None


def levels(pcm, preroll_ms, prompt_ms=None):
    """Measure original 16 kHz PCM, before recognition gain. Use a fixed 200 ms RMS window."""
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float64)
    trigger = preroll_ms * 16
    if prompt_ms is None:
        # The wake callback follows the phrase. Never include the acknowledgement cue.
        signal = samples[max(0, trigger - 24000):trigger]
        quiet = samples[:max(0, trigger - 24000)]
    else:
        # For paired manual recordings the prompt is relative to each upload start.
        # Even the later speaker has had 1.6 s to finish playing its cue.
        prompt = trigger + prompt_ms * 16
        quiet = samples[prompt - 16000:prompt - 3200]
        signal = samples[prompt - 1600:prompt + 64000]
    if len(signal) < 3200:
        return {}
    power = (signal[:len(signal)//320*320].reshape(-1, 320)**2).mean(axis=1)
    level = _db(np.convolve(power, np.ones(10) / 10, 'valid').max())
    noise = None
    if len(quiet) >= 3200:
        noise = _db(np.median((quiet[:len(quiet)//320*320].reshape(-1, 320)**2).mean(axis=1)))
    return dict(level=level, noise=noise,
                margin=round(level-noise, 1) if level is not None and noise is not None else None,
                peak=_db(np.max(np.abs(signal))**2), clipped=int((np.abs(signal) >= 32760).sum()))


@dataclass
class Slot:
    unit: dict
    offered: bool = False
    confirmed: bool = False
    received: float | None = None
    entry: dict | None = None
    error: str = ''


class Trial:
    def __init__(self, mode, units, now, series=None):
        self.id = uuid.uuid4().hex
        self.series = series
        self.created = time.time()
        self.mode = mode
        self.slots = {unit['id']: Slot(unit) for unit in units}
        self.start = now
        self.prompt = now + 2.5 if mode == 'wake' else None
        self.until = now + (8 if mode == 'wake' else 5)
        self.finished = None

    def poll(self, slot, now, busy, model):
        if slot.entry or slot.error or slot.confirmed:
            return False
        if busy or (self.mode == 'wake' and model != slot.unit['wake_model']):
            slot.error = 'Speaker busy or wake model changed'
        elif self.mode == 'wake':
            # Only call a missing upload a miss if idle polling continued past the prompt.
            if self.until <= now < self.until + 3:
                slot.confirmed = True
        elif not slot.offered and now < self.start + 3:
            slot.offered = True
            return True
        return False

    def accept(self, slot, entry, now):
        if now >= self.until:
            return
        # Tag before reading the body. Slow STT, a closed tab or a later trial
        # must never turn a diagnostic wake into a live household command.
        if entry['trigger'] in ('wake', 'followup'):
            entry['acoustic_test'] = self.id
        if slot.entry or slot.error:
            return
        if self.mode == 'wake':
            if entry['trigger'] != 'wake' or now < self.prompt:
                slot.error = 'Unexpected recording before or during the prompt'
                return
            if entry['model_id'] != slot.unit['wake_model']:
                slot.error = 'Wake model changed during trial'
                return
        elif entry['trigger'] != 'touch' or not slot.offered or entry['expected'] != (8000 + entry['preroll_ms'])*32:
            slot.error = 'Expected an eight-second Listen recording'
            return
        entry['acoustic_test'] = self.id
        slot.received, slot.entry = now, entry
        if self.mode == 'pickup' and all(s.entry for s in self.slots.values()):
            first = min(s.received for s in self.slots.values())
            if now - first > 2:
                for s in self.slots.values():
                    s.error = 'Recordings started too far apart. Try again.'
                return
            self.prompt = now + 1.6
            self.until = first + 8
            for s in self.slots.values():
                s.entry['acoustic_prompt_ms'] = round((self.prompt - s.received)*1000)

    def result(self, slot, jobs, now):
        row = dict(unit=slot.unit['id'], name=slot.unit['name'], firmware=slot.unit['firmware'],
                   model=slot.unit['wake_model'], status='waiting')
        entry = slot.entry
        if slot.error:
            row.update(status='invalid', reason=slot.error)
        elif self.mode == 'pickup' and self.prompt is None and now >= self.until:
            row.update(status='invalid', reason='Listen did not start on every speaker')
        elif entry is None:
            if slot.confirmed:
                row.update(status='miss')
            elif now >= self.until + 3:
                row.update(status='invalid', reason='No idle poll to confirm availability')
        elif entry['status'] == 'aborted':
            row.update(status='invalid', reason='Upload interrupted')
        elif not entry.get('job_id'):
            row.update(status='receiving')
        else:
            row.update(status='processing', **entry.get('acoustic_levels', {}))
            try:
                job = jobs.get(entry['job_id'])
            except HTTPException:
                job = {'status': 'error'}
            if job['status'] in ('done', 'no_speech', 'error', 'cancelled'):
                text = job.get('text', '')
                words = ' '.join(re.findall('[a-z]+', text.lower()))
                matched = ' what time is it ' in f' {words} ' if job['status'] in ('done', 'no_speech') else None
                row.update(status='wake' if self.mode == 'wake' else 'pickup',
                           text=text, matched=matched, stt=job['status'])
        if now >= self.start + 40 and row['status'] in ('waiting', 'receiving', 'processing'):
            row.update(status='invalid', reason='Trial timed out')
        return row

    def snapshot(self, jobs, now):
        if self.finished:
            return self.finished
        rows = [self.result(slot, jobs, now) for slot in self.slots.values()]
        if all(row['status'] in ('wake', 'miss', 'pickup', 'invalid') for row in rows):
            phase, seconds = 'done', 0
        elif self.prompt is None:
            phase, seconds = 'connecting', self.until - now
        elif now < self.prompt:
            phase, seconds = 'quiet', self.prompt - now
        elif now < self.prompt + 4:
            phase, seconds = 'speak', self.prompt + 4 - now
        else:
            phase, seconds = 'processing', 0
        result = dict(id=self.id, mode=self.mode, phase=phase, seconds=max(0, seconds), rows=rows)
        if self.series:
            result['gain_db'] = self.series.gain_db
        if phase == 'done':
            self.finished = result
        return result


class AcousticTests:
    """One short trial at a time. No new background listener or recording store."""
    def __init__(self, fleet, clock=time.monotonic):
        self.fleet = fleet
        self.clock = clock
        self.latest = None
        self.ready = {}
        self.log = ComparisonLog(fleet.state)
        router = fleet.router

        @router.get('/api/acoustics')
        async def choices():
            # Optional local installation labels, keyed by paired unit ID.
            try:
                mounts = json.loads((fleet.state.directory/'acoustic-mounts.json').read_text('utf-8'))
            except (OSError, ValueError):
                mounts = {}
            if not isinstance(mounts, dict):
                mounts = {}
            return [dict(unit, mount=mounts.get(unit['id']) if mounts.get(unit['id']) in ('V4', 'V5') else None)
                    for unit in fleet.state.units()]

        @router.post('/api/acoustics', status_code=201)
        async def start(request: StartTrial):
            step = request.series
            if step and (len(request.units) != 2 or step.step > 3 + 3*step.repeats
                         or request.mode != ('pickup' if step.step <= 3 else 'wake')):
                raise HTTPException(400, 'Invalid paired test step.')
            now = self.clock()
            if self.latest and self.latest.snapshot(fleet.jobs, now)['phase'] != 'done':
                raise HTTPException(409, 'Another speaker test is still running.')
            units = {u['id']: u for u in fleet.state.units()}
            if len(set(request.units)) != len(request.units) or not all(uid in units for uid in request.units):
                raise HTTPException(400, 'Select distinct paired speakers.')
            for uid in request.units:
                unit = units[uid]
                if (now - self.ready.get(uid, -math.inf) > 5 or uid in fleet.active or fleet.intercom.current(uid)
                        or fleet.commands.get(uid, {}).get('expires', 0) > time.time()):
                    raise HTTPException(409, f"{unit['name']} is busy or offline. Wait for an idle poll.")
                if request.mode == 'wake' and unit['wake_model'] in ('', 'disabled', 'unavailable'):
                    raise HTTPException(409, f"Enable wake detection on {unit['name']} first.")
            self.latest = Trial(request.mode, [units[uid] for uid in request.units], now, step)
            return self.latest.snapshot(fleet.jobs, now)

        @router.get('/api/acoustics/results')
        async def results():
            return await asyncio.to_thread(self.log.recent)

        @router.post('/api/acoustics/{trial_id}/save')
        async def save(trial_id: str):
            # The phone acknowledges playback after both the audio and the trial
            # have finished. Polling alone never turns a backgrounded tab into a miss.
            trial = self.latest
            if not trial or trial.id != trial_id or not trial.series or not trial.finished:
                raise HTTPException(409, 'Only a completed phone trial can be saved.')
            try:
                return await asyncio.to_thread(self.log.save, trial)
            except sqlite3.Error as exc:
                raise HTTPException(503, 'Unable to save this step on the head end.') from exc

        @router.get('/api/acoustics/{trial_id}')
        async def status(trial_id: str):
            if not self.latest or trial_id != self.latest.id:
                raise HTTPException(404, 'Test ended. Start a new trial.')
            return self.latest.snapshot(fleet.jobs, self.clock())

        @router.delete('/api/acoustics/{trial_id}')
        async def cancel(trial_id: str):
            if self.latest and trial_id == self.latest.id:
                self.latest = None
            return {'cancelled': True}

    def reserved(self, uid):
        trial = self.latest
        return trial is not None and not trial.finished and uid in trial.slots and self.clock() < trial.until

    def busy(self, uid):
        self.ready.pop(uid, None)

    def poll(self, uid, busy, model):
        now = self.clock()
        if busy:
            self.busy(uid)
        else:
            self.ready[uid] = now
        trial = self.latest
        if trial and not trial.finished and uid in trial.slots and now < trial.until + 3:
            return trial.poll(trial.slots[uid], now, busy, model)
        return False

    def accept(self, entry):
        uid = entry['unit_id']
        self.busy(uid)
        if self.reserved(uid):
            self.latest.accept(self.latest.slots[uid], entry, self.clock())
