"""Opt-in, isolated Piper benchmark. Uses one local package, no mic, model host or devices."""
import argparse
import json
from pathlib import Path
import statistics
import tempfile
import time

from headend.fleet import Fleet
from headend.reply_stream import ReplyStream, pieces
from headend.state import State
from headend.voices import VoiceService


def timed(call):
    start = time.perf_counter()
    value = call()
    return value, (time.perf_counter()-start)*1000


def check(package):
    with tempfile.TemporaryDirectory() as root:
        state = State(root)
        voice = VoiceService(Path(root)/'voices',builtin=None)
        try:
            key = voice.import_package(package)['voice_id']
            voice.registry.activate(key)
            voice.generate('Warm up the selected voice.',key)
            unit = state.add_unit('Test speaker')['id']
            state.heartbeat(unit,'test','none',True)
            text = "The kitchen sink light is unavailable. Would you like me to check again?"
            first, second = list(pieces(text))
            entry = dict(processing_started_monotonic=time.monotonic())
            call = lambda t: voice.synthesize(t, key)
            plan = ReplyStream(state,unit,entry,call,Fleet.playback_pcm,lambda: True)
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=1) as pool:
                plan.feed(first+' Would',pool)
                plan.future.result(timeout=35)
                offer = state.offer(unit, buffered=True)
                assert offer['buffered']
                final, prefix = state.reply_part(unit,offer['id'],0)
                assert not final and prefix
                state.ack(unit,offer['id'],'playing')
                result = plan.finish(dict(text=text,status='answered'))
                assert result['page_id']==offer['id']
                final, tail = state.reply_part(unit,offer['id'],len(prefix))
                assert final and tail
                state.ack(unit,offer['id'],'delivered')
            assert state.pages()[0]['state']=='delivered'
            assert prefix==Fleet.playback_pcm(call(first)) and tail==Fleet.playback_pcm(call(second))
            test = "The hallway lights are off."
            call(test)
            cache_ms, uncached_ms = [], []
            for _ in range(7):
                _, t = timed(lambda:call(test))
                cache_ms.append(t)
                _, t = timed(lambda:voice.generate(test,key))
                uncached_ms.append(t)
            print(json.dumps(dict(voice=key, first_seconds=len(prefix)/32000, tail_seconds=len(tail)/32000,
                                  first_ready_ms=entry['timings_ms']['first_page_ready'],
                                  cached_ms=round(statistics.median(cache_ms),1),
                                  direct_worker_ms=round(statistics.median(uncached_ms),1)),indent=2))
        finally:
            voice.close()


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package",type=Path)
    check(parser.parse_args().package.resolve())
